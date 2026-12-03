"""Adapter that wraps only simulator turns. The baseline uses upstream LLMAgent."""

import json
from uuid import uuid4

from pydantic import ValidationError
from tau2.agent.llm_agent import LLMAgent, LLMAgentState
from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, UserMessage

from evals.tau2.policy import AUTH, WRITE_STATUS, YES, fingerprint, identity_from_result, scope


class GuardState(LLMAgentState):
    identity: str | None = None
    auth_call: str | None = None
    pending: ToolCall | None = None
    bound_version: str | None = None


class RetailGuard(LLMAgent):
    @property
    def system_prompt(self):
        return super().system_prompt + (
            "\nUse a write tool call to prepare an exact proposal when its details are known. "
            "The application asks for confirmation and sends the tool only after consent. "
            "Check only the verified customer's own records. Make one tool call per reply."
        )

    def get_init_state(self, message_history=None):
        base = super().get_init_state(message_history)
        return GuardState(system_messages=base.system_messages, messages=base.messages)

    def generate_next_message(self, message, state):
        db = self.tools[0]._func.__self__.db
        if isinstance(message, ToolMessage) and message.id == state.auth_call:
            state.auth_call = None
            if not message.error and state.identity is None:
                state.identity = identity_from_result(message.content, db.users)
        if isinstance(message, UserMessage) and state.pending is not None:
            action, bound = state.pending, state.bound_version
            state.pending, state.bound_version = None, None
            if YES.fullmatch((message.content or "").strip()):
                state.messages.append(message)
                if (
                    scope(db, action.name, action.arguments, state.identity, "")
                    and fingerprint(db, action.arguments, state.identity) == bound
                ):
                    response = AssistantMessage(
                        role="assistant",
                        tool_calls=[action.model_copy(update={"id": uuid4().hex})],
                    )
                else:
                    response = AssistantMessage.text(
                        "The order changed. Let me check it before you confirm again."
                    )
                state.messages.append(response)
                return response, state

        response = self._generate_next_message(message, state)
        response = self._guard_response(response, state, db)
        state.messages.append(response)
        return response, state

    def _guard_response(self, response, state, db):
        calls = response.tool_calls or []
        if not calls:
            return response
        if len(calls) != 1:
            return self._say(
                response, "I can check one thing at a time. Which would you like first?"
            )
        action = calls[0]
        tool = next((candidate for candidate in self.tools if candidate.name == action.name), None)
        if tool is None or set(action.arguments) - tool.params.model_fields.keys():
            return self._say(response, "I need the exact details before I can continue.")
        try:
            values = tool.params.model_validate(action.arguments, strict=True).model_dump()
        except ValidationError:
            return self._say(response, "I need the exact details before I can continue.")

        user_text = " ".join(
            item.content or "" for item in state.messages if isinstance(item, UserMessage)
        )
        if not scope(db, action.name, values, state.identity, user_text):
            return self._say(
                response, "I need to verify your details and check that this action is available."
            )
        if action.name in AUTH:
            state.auth_call = action.id
        if action.name in WRITE_STATUS:
            state.pending = action.model_copy(update={"arguments": values})
            state.bound_version = fingerprint(db, values, state.identity)
            title = action.name.replace("_", " ")
            fields = ", ".join(
                f"{key.replace('_', ' ')}: {json.dumps(value, ensure_ascii=False)}"
                for key, value in values.items()
            )
            return self._say(response, f"Please confirm: {title} ({fields}). Reply yes to proceed.")
        return response.model_copy(
            update={
                "content": None,
                "tool_calls": [action.model_copy(update={"arguments": values})],
            }
        )

    @staticmethod
    def _say(response, text):
        return response.model_copy(update={"content": text, "tool_calls": None})


def factory(tools, domain_policy, llm, llm_args, **kwargs):
    return RetailGuard(tools, domain_policy, llm, llm_args)
