"""Read-only PostgreSQL assessment; fixture mode remains commerce.demo."""

from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from decisionops.domain.read_tools import (
    AssessmentRequest,
    read_assessment,
    unavailable_assessment,
)


def database_assessment(engine, order_id, shipment_id, items):
    request = AssessmentRequest(order_id, shipment_id, items)
    now = datetime.now(timezone.utc)
    try:
        with engine.connect() as connection:
            with connection.begin():
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
                # Database-backed assessment always uses the actual database clock.
                now = connection.exec_driver_sql("SELECT CURRENT_TIMESTAMP").scalar_one()
                result = read_assessment(connection, request, now)
                readonly = (
                    connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
                )
        result.update(read_only=readonly, database_status="available")
    except SQLAlchemyError as error:
        # No partial success survives a failed snapshot; history never becomes empty.
        result = unavailable_assessment(request, now, type(error).__name__)
        result.update(read_only=True, database_status="unavailable")
    result.update(schema_version=1, kind="commerce_database_assessment", as_of=now.isoformat())
    return result
