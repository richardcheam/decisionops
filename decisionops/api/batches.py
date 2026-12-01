"""Staff-only endpoints for starting and reading investigation batches."""

from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from decisionops.agents import batches

CaseId = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S+$")]
RequestId = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S+$")]


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_ids: list[CaseId] = Field(min_length=1, max_length=batches.MAX_CASES)
    request_id: RequestId | None = None


def install(router, *, transaction, staff, mutation, engine, store_id, mode, model):
    @router.post("/cases/investigate-batch", status_code=202, dependencies=[Depends(mutation)])
    def start_batch(body: BatchRequest, actor: str = Depends(staff)):
        try:
            with transaction() as connection:
                return batches.start(
                    connection,
                    engine,
                    store_id,
                    actor,
                    body.case_ids,
                    mode,
                    model,
                    request_id=body.request_id,
                )
        except LookupError:
            raise HTTPException(404, "Case not found") from None
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @router.get("/investigation-batches/{batch_id}")
    def batch_view(batch_id: str, actor: str = Depends(staff)):
        try:
            with transaction(True) as connection:
                return batches.view(connection, store_id, batch_id)
        except LookupError:
            raise HTTPException(404, "Batch not found") from None
