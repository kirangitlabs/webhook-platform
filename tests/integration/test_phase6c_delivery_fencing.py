"""Phase 6c worker fencing and replay-cycle tests using committed PostgreSQL rows."""

import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from app.core.endpoint_secrets import encrypt_endpoint_secret
from app.core.time import utc_now
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.endpoint import Endpoint
from app.models.event import Event as WebhookEvent
from app.models.user import User
from app.services.delivery import process_delivery
from app.services.sweeper import claim_due_deliveries, sweep_due_deliveries
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

URL = "https://phase6c.example.test/hook"


@pytest.fixture(autouse=True)
def public_mock_receiver_dns(monkeypatch):
    original_getaddrinfo = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host.endswith(".example.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))]
        return original_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def _seed(engine: Engine, *, replay_count: int = 0, attempt_base: int = 0):
    user_id, endpoint_id, event_id, delivery_id = (uuid4() for _ in range(4))
    secret = "phase6c-test-signing-secret"
    with Session(engine) as db:
        db.add(User(id=user_id, email=f"phase6c-{user_id}@example.test", password_hash="test"))
        db.flush()
        db.add(
            Endpoint(
                id=endpoint_id,
                user_id=user_id,
                url=URL,
                event_types=["phase6c.test"],
                signing_secret_encrypted=encrypt_endpoint_secret(secret, endpoint_id),
            )
        )
        db.add(
            WebhookEvent(
                id=event_id,
                user_id=user_id,
                event_type="phase6c.test",
                payload={"test": True},
                payload_hash="a" * 64,
            )
        )
        db.flush()
        db.add(
            Delivery(
                id=delivery_id,
                user_id=user_id,
                endpoint_id=endpoint_id,
                event_id=event_id,
                status="pending",
                next_attempt_at=utc_now() - timedelta(seconds=1),
                replay_count=replay_count,
                attempt_base=attempt_base,
                last_replayed_at=utc_now() if replay_count else None,
            )
        )
        db.commit()
    return user_id, delivery_id


def _cleanup(engine: Engine, user_id: UUID) -> None:
    with Session(engine) as db:
        db.execute(delete(User).where(User.id == user_id))
        db.commit()


def _worker_sessions(engine: Engine, monkeypatch):
    sessions: list[Session] = []

    def factory() -> Session:
        db = Session(engine, expire_on_commit=False)
        sessions.append(db)
        return db

    monkeypatch.setattr("app.services.delivery.SessionLocal", factory)
    return sessions


def _snapshot(db: Session, delivery_id: UUID) -> tuple:
    delivery = db.get(Delivery, delivery_id)
    assert delivery is not None
    return (
        delivery.status,
        delivery.next_attempt_at,
        delivery.lease_token,
        delivery.lease_expires_at,
        delivery.updated_at,
        delivery.attempt_base,
        delivery.replay_count,
        delivery.last_replayed_at,
    )


def _attempts(engine: Engine, delivery_id: UUID) -> list[DeliveryAttempt]:
    with Session(engine) as db:
        return db.scalars(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.delivery_id == delivery_id)
            .order_by(DeliveryAttempt.attempt_number)
        ).all()


def test_phase6c_01_expiry_during_http_with_same_token_is_stale(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    sessions = _worker_sessions(test_engine, monkeypatch)

    def expire_same_token(_request):
        with Session(test_engine) as db:
            before = db.get(Delivery, delivery_id)
            token = before.lease_token
            db.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id)
                .values(lease_expires_at=func.clock_timestamp() + text("INTERVAL '250 ms'"))
            )
            db.commit()
            after = db.get(Delivery, delivery_id)
            assert after.lease_token == token
        sleep(0.35)
        return httpx.Response(200)

    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(side_effect=expire_same_token)
            assert process_delivery(delivery_id) == "stale"
        attempt = _attempts(test_engine, delivery_id)[0]
        assert attempt.outcome == "stale_worker"
        assert sessions[0].in_transaction() is False
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_02_worker_holds_no_transaction_or_connection_during_http(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    sessions = _worker_sessions(test_engine, monkeypatch)
    try:
        with respx.mock(assert_all_called=True) as router:

            def inspect_http(_request):
                assert sessions[0].in_transaction() is False
                assert test_engine.pool.checkedout() == 0
                return httpx.Response(200)

            router.post(URL).mock(side_effect=inspect_http)
            assert process_delivery(delivery_id) == "succeeded"
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_03_finalization_waiting_for_row_lock_rechecks_expiry(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)
    request_seen, release_http = Event(), Event()

    def block_http(_request):
        request_seen.set()
        assert release_http.wait(5)
        return httpx.Response(200)

    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(side_effect=block_http)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(process_delivery, delivery_id)
                assert request_seen.wait(5)
                locker = Session(test_engine)
                locker.execute(
                    select(Delivery).where(Delivery.id == delivery_id).with_for_update()
                ).scalar_one()
                locker.execute(
                    update(Delivery)
                    .where(Delivery.id == delivery_id)
                    .values(lease_expires_at=func.clock_timestamp() + text("INTERVAL '500 ms'"))
                )
                release_http.set()
                started = monotonic()
                sleep(0.8)
                assert not future.done()
                locker.commit()
                assert future.result(timeout=5) == "stale"
                assert monotonic() - started >= 0.5
                locker.close()
        attempt = _attempts(test_engine, delivery_id)[0]
        assert attempt.outcome == "stale_worker"
        with Session(test_engine) as db:
            delivery = db.get(Delivery, delivery_id)
            assert delivery.status == "retrying"
            assert delivery.lease_token is not None
    finally:
        release_http.set()
        _cleanup(test_engine, user_id)


def test_phase6c_04_replay_count_change_alone_fences_old_worker(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine, replay_count=1, attempt_base=0)
    _worker_sessions(test_engine, monkeypatch)
    before = None

    def bump_generation(_request):
        nonlocal before
        with Session(test_engine) as db:
            before = _snapshot(db, delivery_id)
            db.execute(
                text("UPDATE deliveries SET replay_count = 2 WHERE id = :delivery_id"),
                {"delivery_id": delivery_id},
            )
            db.commit()
        return httpx.Response(200)

    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(side_effect=bump_generation)
            assert process_delivery(delivery_id) == "stale"
        with Session(test_engine) as db:
            after = _snapshot(db, delivery_id)
        assert before is not None
        assert after == (*before[:6], 2, before[7])
        attempt = _attempts(test_engine, delivery_id)[0]
        assert attempt.outcome == "stale_worker"
    finally:
        _cleanup(test_engine, user_id)


@pytest.mark.parametrize(
    ("status_code", "expected_outcome"), [(200, "succeeded"), (503, "http_error")]
)
def test_phase6c_05_late_result_cannot_overwrite_replay_reset(
    test_engine, monkeypatch, status_code, expected_outcome
):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)
    replay_snapshot = None

    def reset_cycle(_request):
        nonlocal replay_snapshot
        with Session(test_engine) as db:
            db.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id)
                .values(
                    status="pending",
                    next_attempt_at=func.clock_timestamp(),
                    attempt_base=1,
                    replay_count=1,
                    last_replayed_at=func.clock_timestamp(),
                    updated_at=func.clock_timestamp(),
                )
            )
            db.commit()
            replay_snapshot = _snapshot(db, delivery_id)
        return httpx.Response(status_code)

    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(side_effect=reset_cycle)
            assert process_delivery(delivery_id) == "stale"
        with Session(test_engine) as db:
            assert _snapshot(db, delivery_id) == replay_snapshot
        attempt = _attempts(test_engine, delivery_id)[0]
        assert attempt.outcome == "stale_worker"
        assert attempt.response_status_code == status_code
        assert expected_outcome == ("succeeded" if status_code == 200 else "http_error")
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_06_stale_worker_does_not_overwrite_closed_attempt(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)

    def close_and_fence_attempt(_request):
        with Session(test_engine) as db:
            attempt = db.scalar(
                select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
            )
            assert attempt is not None
            db.execute(
                update(DeliveryAttempt)
                .where(DeliveryAttempt.id == attempt.id)
                .values(
                    outcome="succeeded",
                    completed_at=func.clock_timestamp(),
                    response_status_code=202,
                    response_duration_ms=12.5,
                    error_category=None,
                    error_message=None,
                )
            )
            db.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id)
                .values(
                    lease_token=uuid4(),
                    lease_expires_at=func.clock_timestamp() + text("INTERVAL '1 minute'"),
                )
            )
            db.commit()
        return httpx.Response(503)

    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(side_effect=close_and_fence_attempt)
            assert process_delivery(delivery_id) == "stale"
        attempt = _attempts(test_engine, delivery_id)[0]
        assert (attempt.outcome, attempt.response_status_code, attempt.response_duration_ms) == (
            "succeeded",
            202,
            12.5,
        )
        with Session(test_engine) as db:
            assert db.get(Delivery, delivery_id).status == "retrying"
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_07_three_cycles_keep_global_attempt_numbers(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)
    try:
        with respx.mock(assert_all_called=True) as router:
            route = router.post(URL).mock(return_value=httpx.Response(503))
            for generation in range(3):
                for cycle_attempt in range(1, 9):
                    with Session(test_engine) as db:
                        db.execute(
                            update(Delivery)
                            .where(Delivery.id == delivery_id)
                            .values(
                                next_attempt_at=func.clock_timestamp() - text("INTERVAL '1 second'")
                            )
                        )
                        db.commit()
                    result = process_delivery(delivery_id)
                    assert result == ("dead" if cycle_attempt == 8 else "retrying")
                if generation < 2:
                    with Session(test_engine) as db:
                        highest = db.scalar(
                            select(func.max(DeliveryAttempt.attempt_number)).where(
                                DeliveryAttempt.delivery_id == delivery_id
                            )
                        )
                        db.execute(
                            update(Delivery)
                            .where(Delivery.id == delivery_id)
                            .values(
                                status="pending",
                                next_attempt_at=func.clock_timestamp(),
                                attempt_base=highest,
                                replay_count=generation + 1,
                                last_replayed_at=func.clock_timestamp(),
                            )
                        )
                        db.commit()
            attempts = _attempts(test_engine, delivery_id)
            assert [attempt.attempt_number for attempt in attempts] == list(range(1, 25))
            assert [
                sum(base < attempt.attempt_number <= base + 8 for attempt in attempts)
                for base in (0, 8, 16)
            ] == [8, 8, 8]
            assert route.call_count == 24
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_08_new_cycle_retry_backoff_starts_at_thirty_seconds(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)
    bounds = []

    def zero_jitter(low, high):
        bounds.append((low, high))
        return low

    monkeypatch.setattr("app.services.delivery.random.uniform", zero_jitter)
    try:
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(return_value=httpx.Response(503))
            assert process_delivery(delivery_id) == "retrying"
            with Session(test_engine) as db:
                db.execute(
                    update(Delivery)
                    .where(Delivery.id == delivery_id)
                    .values(
                        status="pending",
                        next_attempt_at=func.clock_timestamp(),
                        attempt_base=1,
                        replay_count=1,
                        last_replayed_at=func.clock_timestamp(),
                    )
                )
                db.commit()
            assert process_delivery(delivery_id) == "retrying"
        assert bounds == [(0.0, 15.0), (0.0, 15.0)]
        attempts = _attempts(test_engine, delivery_id)
        assert [attempt.attempt_number for attempt in attempts] == [1, 2]
        with Session(test_engine) as db:
            delivery = db.get(Delivery, delivery_id)
            remaining = (delivery.next_attempt_at - utc_now()).total_seconds()
            assert 14 <= remaining <= 16
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_09_concurrent_duplicate_tasks_make_one_http_call(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)
    started, release = Event(), Event()
    claim = claim_due_deliveries(session_factory=lambda: Session(test_engine))[0]

    def held_response(_request):
        started.set()
        assert release.wait(5)
        return httpx.Response(200)

    try:
        with respx.mock(assert_all_called=True) as router:
            route = router.post(URL).mock(side_effect=held_response)
            with ThreadPoolExecutor(max_workers=1) as executor:
                first = executor.submit(process_delivery, delivery_id, claim.lease_token)
                assert started.wait(5)
                assert process_delivery(delivery_id, claim.lease_token) == "stale"
                release.set()
                assert first.result(timeout=5) == "succeeded"
            assert route.call_count == 1
        assert len(_attempts(test_engine, delivery_id)) == 1
    finally:
        release.set()
        _cleanup(test_engine, user_id)


def test_phase6c_10_crash_on_eighth_attempt_never_creates_ninth(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    previous = utc_now() - timedelta(minutes=1)
    with Session(test_engine) as db:
        db.add_all(
            [
                DeliveryAttempt(
                    delivery_id=delivery_id,
                    attempt_number=n,
                    started_at=previous,
                    completed_at=previous,
                    outcome="http_error",
                    response_status_code=503,
                )
                for n in range(1, 8)
            ]
        )
        db.execute(
            update(Delivery)
            .where(Delivery.id == delivery_id)
            .values(status="retrying", next_attempt_at=previous)
        )
        db.commit()
    _worker_sessions(test_engine, monkeypatch)

    def crash(*_args, **_kwargs):
        raise RuntimeError("simulated process crash")

    try:
        monkeypatch.setattr(httpx.Client, "send", crash)
        with pytest.raises(RuntimeError, match="simulated process crash"):
            process_delivery(delivery_id)
        assert _attempts(test_engine, delivery_id)[-1].outcome == "in_progress"
        with Session(test_engine) as db:
            db.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id)
                .values(
                    lease_expires_at=func.clock_timestamp() - text("INTERVAL '1 second'"),
                    next_attempt_at=func.clock_timestamp() - text("INTERVAL '1 second'"),
                )
            )
            db.commit()
        assert process_delivery(delivery_id) == "dead"
        assert [attempt.attempt_number for attempt in _attempts(test_engine, delivery_id)] == list(
            range(1, 9)
        )
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_11_sweeper_dispatches_replay_reset_delivery(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine, replay_count=1, attempt_base=8)
    _worker_sessions(test_engine, monkeypatch)
    published = []
    try:
        result = sweep_due_deliveries(
            session_factory=lambda: Session(test_engine),
            publisher=lambda row_id, token: published.append((row_id, token)),
        )
        assert result == {"claimed": 1, "dispatched": 1, "failed": 0}
        assert len(published) == 1 and published[0][0] == delivery_id
        token = published[0][1]
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(return_value=httpx.Response(200))
            assert process_delivery(delivery_id, token) == "succeeded"
        assert _attempts(test_engine, delivery_id)[0].attempt_number == 9
    finally:
        _cleanup(test_engine, user_id)


def test_phase6c_12_unexpected_httpx_invalid_url_remains_recoverable(test_engine, monkeypatch):
    user_id, delivery_id = _seed(test_engine)
    _worker_sessions(test_engine, monkeypatch)

    def invalid_url(*_args, **_kwargs):
        raise httpx.InvalidURL("simulated invalid URL")

    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(httpx.Client, "send", invalid_url)
            with pytest.raises(httpx.InvalidURL):
                process_delivery(delivery_id)
        first = _attempts(test_engine, delivery_id)[0]
        assert first.outcome == "in_progress" and first.completed_at is None
        with Session(test_engine) as db:
            db.execute(
                update(Delivery)
                .where(Delivery.id == delivery_id)
                .values(
                    lease_expires_at=func.clock_timestamp() - text("INTERVAL '1 second'"),
                    next_attempt_at=func.clock_timestamp() - text("INTERVAL '1 second'"),
                )
            )
            db.commit()
        with respx.mock(assert_all_called=True) as router:
            router.post(URL).mock(return_value=httpx.Response(200))
            assert process_delivery(delivery_id) == "succeeded"
        attempts = _attempts(test_engine, delivery_id)
        assert [attempt.attempt_number for attempt in attempts] == [1, 2]
        assert attempts[0].outcome == "in_progress"
        assert attempts[1].outcome == "succeeded"
    finally:
        _cleanup(test_engine, user_id)
