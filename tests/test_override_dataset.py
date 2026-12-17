from evals.resolution.override_dataset import DATASET, dataset_items, publish, suggestions


def test_override_dataset_keeps_structured_review_and_omits_staff_notes():
    from unittest.mock import Mock

    rows = [
        {
            "id": "opaque-record-id",
            "details": {
                "recommendation": "refund",
                "decision": "reject",
                "value_minor": 2900,
                "currency": "EUR",
                "code": "policy_too_lenient",
                "note": "Private staff note",
                "actor": "Private staff name",
            },
        }
    ]
    items = list(dataset_items(rows))
    assert "Private" not in repr(items)
    assert items[0]["expected_output"] == {"staff_decision": "reject"}
    candidate = suggestions(items, 3000)
    assert candidate["review_required"]
    assert candidate["suggestions"][0]["limit_minor"] == 2899
    client = Mock()
    publish(client, items)
    client.create_dataset_item.assert_called_once_with(dataset_name=DATASET, **items[0])
