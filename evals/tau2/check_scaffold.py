"""Exercise a guarded write on a regular retail record using scripted model turns."""

from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, UserMessage
from tau2.domains.retail.environment import get_environment

from evals.tau2.scaffold import factory


def main():
    environment = get_environment()
    data = environment.tools.db
    order = next(row for row in data.orders.values() if row.status == "pending")
    user = data.users[order.user_id]
    agent = factory(environment.get_tools(), environment.get_policy(), "fake", {})
    state = agent.get_init_state()
    lookup = ToolCall(id="auth-read", name="find_user_id_by_email", arguments={"email": user.email})
    write = ToolCall(
        id="prepare",
        name="cancel_pending_order",
        arguments={"order_id": order.order_id, "reason": "ordered by mistake"},
    )

    def scripted(action):
        def generate(message, saved):
            saved.messages.append(message)
            return AssistantMessage(role="assistant", tool_calls=[action])

        return generate

    agent._generate_next_message = scripted(lookup)
    read, state = agent.generate_next_message(UserMessage(role="user", content=user.email), state)
    assert read.tool_calls == [lookup]
    observed = environment.use_tool(lookup.name, **lookup.arguments)
    agent._generate_next_message = scripted(write)
    proposal, state = agent.generate_next_message(
        ToolMessage(role="tool", id=lookup.id, content=observed), state
    )
    assert proposal.tool_calls is None
    assert "Reply yes" in proposal.content
    assert order.status == "pending"
    permitted, state = agent.generate_next_message(
        UserMessage(role="user", content="Yes, I confirm."), state
    )
    assert permitted.tool_calls[0].arguments == write.arguments
    assert state.pending is None
    environment.use_tool(permitted.tool_calls[0].name, **permitted.tool_calls[0].arguments)
    assert data.orders[order.order_id].status == "cancelled"
    print(
        "Scripted model: verified identity, bound proposal, explicit confirmation and one retail write."
    )


if __name__ == "__main__":
    main()
