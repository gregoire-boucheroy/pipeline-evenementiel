"""Tests unitaires du worker : AWS est simulé par moto, Floci n'est pas nécessaire."""

import hashlib
import json
import logging
import os
import sys

import boto3
import pytest
from moto import mock_aws
from prometheus_client import REGISTRY

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.pop("AWS_ENDPOINT_URL", None)
os.environ.update(AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test", AWS_DEFAULT_REGION="us-east-1")

import worker  # noqa: E402


@pytest.fixture
def aws_env():
    with mock_aws():
        s3, sqs = boto3.client("s3"), boto3.client("sqs")
        s3.create_bucket(Bucket="uploads")
        url = sqs.create_queue(QueueName="jobs")["QueueUrl"]
        boto3.client("dynamodb").create_table(
            TableName="results",
            KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "job_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        table = boto3.resource("dynamodb").Table("results")
        yield s3, sqs, url, table


def send_and_receive(sqs, url, body):
    sqs.send_message(QueueUrl=url, MessageBody=body)
    return sqs.receive_message(QueueUrl=url)["Messages"][0]


def test_compute_stats():
    data = b"un deux trois\nquatre\n"
    assert worker.compute_stats(data) == {
        "lines": 2, "words": 4, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
    }


def test_compute_stats_binary_does_not_crash():
    stats = worker.compute_stats(bytes(range(256)))
    assert stats["bytes"] == 256


def test_valid_message_gives_done(aws_env):
    s3, sqs, url, table = aws_env
    s3.put_object(Bucket="uploads", Key="j1/a.txt", Body=b"a b\nc\n")
    msg = send_and_receive(sqs, url, json.dumps({"job_id": "j1", "bucket": "uploads", "key": "j1/a.txt"}))
    worker.handle(msg, sqs, url, s3, table)
    item = table.get_item(Key={"job_id": "j1"})["Item"]
    assert item["status"] == "DONE"
    assert (item["lines"], item["words"], item["bytes"]) == (2, 3, 6)
    assert item["filename"] == "a.txt"
    # le message a été supprimé de la queue
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
    assert attrs["ApproximateNumberOfMessages"] == "0"
    assert attrs["ApproximateNumberOfMessagesNotVisible"] == "0"


def test_missing_object_gives_failed(aws_env):
    s3, sqs, url, table = aws_env
    msg = send_and_receive(sqs, url, json.dumps({"job_id": "j2", "bucket": "uploads", "key": "j2/absent"}))
    worker.handle(msg, sqs, url, s3, table)
    item = table.get_item(Key={"job_id": "j2"})["Item"]
    assert item["status"] == "FAILED"
    assert "introuvable" in item["error"]


def test_invalid_json_is_retried_not_crashing(aws_env):
    s3, sqs, url, table = aws_env
    msg = send_and_receive(sqs, url, "ceci n'est pas du JSON")
    worker.handle(msg, sqs, url, s3, table)  # ne doit pas lever d'exception
    # visibilité remise à 0 : le message est immédiatement re-livrable (puis DLQ)
    again = sqs.receive_message(QueueUrl=url)["Messages"]
    assert again[0]["Body"] == "ceci n'est pas du JSON"


def test_sigterm_stops_loop():
    worker.running = True
    worker.stop(15, None)
    assert worker.running is False


def test_done_item_keeps_submitted_at_and_adds_processed_at(aws_env):
    s3, sqs, url, table = aws_env
    s3.put_object(Bucket="uploads", Key="j3/rapport.txt", Body=b"x\n")
    body = {"job_id": "j3", "bucket": "uploads", "key": "j3/rapport.txt", "submitted_at": "2026-01-01T00:00:00+00:00"}
    worker.handle(send_and_receive(sqs, url, json.dumps(body)), sqs, url, s3, table)
    item = table.get_item(Key={"job_id": "j3"})["Item"]
    assert item["submitted_at"] == "2026-01-01T00:00:00+00:00"
    assert item["processed_at"] >= item["submitted_at"]
    assert item["sha256"] == hashlib.sha256(b"x\n").hexdigest()
    # attributs exactement ceux du contrat (docs/CONTRAT.md, item DynamoDB à plat)
    assert set(item) == {"job_id", "status", "filename", "submitted_at", "processed_at",
                         "lines", "words", "bytes", "sha256"}


def test_missing_bucket_gives_failed(aws_env):
    s3, sqs, url, table = aws_env
    body = json.dumps({"job_id": "j4", "bucket": "n-existe-pas", "key": "j4/a.txt"})
    worker.handle(send_and_receive(sqs, url, body), sqs, url, s3, table)
    item = table.get_item(Key={"job_id": "j4"})["Item"]
    assert item["status"] == "FAILED"
    assert set(item) == {"job_id", "status", "filename", "processed_at", "error"}


def test_message_without_key_is_retried(aws_env):
    s3, sqs, url, table = aws_env
    msg = send_and_receive(sqs, url, json.dumps({"job_id": "j5"}))
    worker.handle(msg, sqs, url, s3, table)  # KeyError attrapée : pas de crash
    assert sqs.receive_message(QueueUrl=url)["Messages"][0]["Body"] == msg["Body"]
    assert "Item" not in table.get_item(Key={"job_id": "j5"})


def test_poison_message_ends_in_dlq_after_3_receives(aws_env):
    s3, sqs, url, table = aws_env
    dlq_url = sqs.create_queue(QueueName="jobs-dlq")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    policy = json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"})
    sqs.set_queue_attributes(QueueUrl=url, Attributes={"RedrivePolicy": policy})
    sqs.send_message(QueueUrl=url, MessageBody="pas du JSON")
    for _ in range(3):
        worker.handle(sqs.receive_message(QueueUrl=url)["Messages"][0], sqs, url, s3, table)
    # 4e réception : SQS a déplacé le message en DLQ, la queue principale est vide
    assert "Messages" not in sqs.receive_message(QueueUrl=url)
    assert sqs.receive_message(QueueUrl=dlq_url)["Messages"][0]["Body"] == "pas du JSON"


def test_failure_metrics_are_counted(aws_env):
    s3, sqs, url, table = aws_env
    before = REGISTRY.get_sample_value("jobs_failed_total")
    worker.handle(send_and_receive(sqs, url, "{"), sqs, url, s3, table)
    assert REGISTRY.get_sample_value("jobs_failed_total") == before + 1


def setup_dlq(sqs, url):
    dlq_url = sqs.create_queue(QueueName="jobs-dlq")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    policy = json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"})
    sqs.set_queue_attributes(QueueUrl=url, Attributes={"RedrivePolicy": policy})
    return dlq_url


def receive_with_count(sqs, url):
    """Comme la boucle du worker : on demande ApproximateReceiveCount."""
    return sqs.receive_message(QueueUrl=url, AttributeNames=["ApproximateReceiveCount"])["Messages"][0]


def test_readable_job_marked_failed_before_dlq(aws_env):
    s3, sqs, url, table = aws_env
    dlq_url = setup_dlq(sqs, url)
    # item PENDING écrit par l'API ; message sans "key" : process() échoue à chaque fois
    table.put_item(Item={"job_id": "j7", "status": "PENDING", "filename": "r.txt", "submitted_at": "2026-01-01"})
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps({"job_id": "j7"}))
    for attempt in range(1, 4):
        worker.handle(receive_with_count(sqs, url), sqs, url, s3, table)
        status = table.get_item(Key={"job_id": "j7"})["Item"]["status"]
        assert status == ("FAILED" if attempt == 3 else "PENDING")
    item = table.get_item(Key={"job_id": "j7"})["Item"]
    assert "DLQ" in item["error"]
    assert (item["filename"], item["submitted_at"]) == ("r.txt", "2026-01-01")  # update_item garde les champs de l'API
    assert "processed_at" in item
    # le message part quand même en DLQ pour examen
    assert "Messages" not in sqs.receive_message(QueueUrl=url)
    assert json.loads(sqs.receive_message(QueueUrl=dlq_url)["Messages"][0]["Body"]) == {"job_id": "j7"}


def test_invalid_json_goes_to_dlq_without_item(aws_env):
    s3, sqs, url, table = aws_env
    dlq_url = setup_dlq(sqs, url)
    sqs.send_message(QueueUrl=url, MessageBody="pas du JSON")
    for _ in range(3):
        worker.handle(receive_with_count(sqs, url), sqs, url, s3, table)  # ne plante jamais
    assert table.scan()["Count"] == 0
    assert "Messages" not in sqs.receive_message(QueueUrl=url)  # 4e réception : SQS le déplace en DLQ
    assert sqs.receive_message(QueueUrl=dlq_url)["Messages"][0]["Body"] == "pas du JSON"


def test_failed_before_dlq_never_overwrites_done(aws_env, caplog):
    s3, sqs, url, table = aws_env
    setup_dlq(sqs, url)
    table.put_item(Item={"job_id": "j8", "status": "DONE", "lines": 1})
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps({"job_id": "j8"}))
    caplog.set_level(logging.INFO, logger="worker")
    for _ in range(3):
        worker.handle(receive_with_count(sqs, url), sqs, url, s3, table)
    assert table.get_item(Key={"job_id": "j8"})["Item"] == {"job_id": "j8", "status": "DONE", "lines": 1}
    # refus de la condition = cas normal : journalisé en INFO, pas de fausse alerte ERROR
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(r.levelno == logging.INFO and "j8 non marqué FAILED" in r.getMessage() for r in caplog.records)


def test_unknown_job_id_creates_no_item_before_dlq(aws_env, caplog):
    s3, sqs, url, table = aws_env
    dlq_url = setup_dlq(sqs, url)
    # job_id jamais déposé par l'API : pas d'item FAILED « fantôme » sans filename ni submitted_at
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps({"job_id": "inconnu"}))
    caplog.set_level(logging.INFO, logger="worker")
    for _ in range(3):
        worker.handle(receive_with_count(sqs, url), sqs, url, s3, table)
    assert table.scan()["Count"] == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert "Messages" not in sqs.receive_message(QueueUrl=url)  # le message part quand même en DLQ
    assert json.loads(sqs.receive_message(QueueUrl=dlq_url)["Messages"][0]["Body"]) == {"job_id": "inconnu"}


def test_receive_count_parsing():
    assert worker.receive_count({"Attributes": {"ApproximateReceiveCount": "3"}}) == 3
    assert worker.receive_count({}) == 0
    assert worker.receive_count({"Attributes": {"ApproximateReceiveCount": "?"}}) == 0
