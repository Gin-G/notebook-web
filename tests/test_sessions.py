import time
from datetime import timedelta

import pytest

from app import main
from tests.conftest import start


def test_visitors_cannot_see_or_touch_each_others_sessions(gallery, cluster):
    alice, bob = gallery(), gallery("203.0.113.2")
    session = start(alice).json()
    url = f"/api/sessions/{session['session_id']}"
    start(bob)

    assert [s["session_id"] for s in alice.get("/api/sessions").json()] == [session["session_id"]]
    assert session["session_id"] not in bob.get("/api/sessions").text
    for stranger in (bob, gallery()):  # with a cookie, and without
        assert stranger.get(url).status_code == 404
        assert stranger.delete(url).status_code == 404
        assert stranger.post(url + "/interrupt").status_code == 404
    assert alice.get(url).status_code == 200


def test_responses_hold_no_secrets(gallery):
    alice = gallery()
    session = start(alice)
    stored = next(iter(main.session_mgr._sessions.values()))
    for secret in (stored.owner, stored.jupyter_token):
        assert secret not in session.text
    cookie = session.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_cookie_is_secure_behind_https(gallery):
    alice = gallery()
    alice.headers["X-Forwarded-Proto"] = "https"
    assert "secure" in start(alice).headers["set-cookie"].lower()


def test_starting_again_replaces_the_visitors_own_session(gallery, cluster):
    alice, bob = gallery(), gallery("203.0.113.2")
    start(bob)
    first, second = start(alice).json(), start(alice).json()
    assert [s["session_id"] for s in alice.get("/api/sessions").json()] == [second["session_id"]]
    assert alice.get(f"/api/sessions/{first['session_id']}").status_code == 404
    assert len(cluster.pods) == 2  # Bob's is untouched


@pytest.mark.parametrize("settings", [{"maxSessionsPerIp": 2}])
def test_limit_per_address(gallery, cluster):
    assert [start(gallery()).status_code for _ in range(3)] == [202, 202, 429]
    assert start(gallery("203.0.113.2")).status_code == 202
    assert len(cluster.pods) == 3


@pytest.mark.parametrize("settings", [{"maxSessions": 2}])
def test_limit_across_everyone(gallery, cluster):
    codes = [start(gallery(f"203.0.113.{i}")).status_code for i in range(3)]
    assert codes == [202, 202, 429] and len(cluster.pods) == 2


@pytest.mark.parametrize("settings", [{"startsPerIpPerHour": 2}])
def test_start_rate_limit_survives_clearing_cookies(gallery):
    assert [start(gallery()).status_code for _ in range(3)] == [202, 202, 429]


@pytest.mark.parametrize("settings", [{"maxSessions": 1}])
def test_a_refused_visitor_keeps_their_session(gallery):
    alice, bob = gallery(), gallery("203.0.113.2")
    start(alice)
    assert start(bob).status_code == 429
    assert len(alice.get("/api/sessions").json()) == 1
    assert start(alice).status_code == 202  # replacing her own needs no free slot


def test_outdated_page_is_told_to_reload(gallery, cluster):
    assert start(gallery(), notebook_digest="old").status_code == 409
    assert start(gallery(), notebook_id="nope").status_code == 404
    assert cluster.pods == {}


def wait_for(check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def test_missing_image_reports_an_error_and_frees_the_slot(gallery, cluster):
    cluster.waiting_reason = "ImagePullBackOff"
    alice = gallery()
    url = f"/api/sessions/{start(alice).json()['session_id']}"
    assert wait_for(lambda: alice.get(url).json()["status"] == "error")
    assert "couldn't start" in alice.get(url).json()["error"]
    assert wait_for(lambda: cluster.pods == {})


def test_idle_and_expired_sessions_end(gallery, cluster):
    reap = lambda: gallery().portal.call(main.session_mgr.reap_sessions)
    start(gallery())
    session = next(iter(main.session_mgr._sessions.values()))
    session.status = "running"
    assert reap() == 0
    session.last_activity -= timedelta(minutes=16)
    assert reap() == 1 and cluster.pods == {}

    start(gallery())
    session = next(iter(main.session_mgr._sessions.values()))
    session.status = "running"  # busy, but far too old
    session.created_at -= timedelta(hours=3)
    assert reap() == 1 and cluster.pods == {}


def test_a_lost_pod_frees_its_slot(gallery, cluster):
    drop = lambda: gallery().portal.call(main.session_mgr.drop_lost_sessions)
    for lose in (cluster.pods.clear, lambda: setattr(next(iter(cluster.pods.values())).status, "phase", "Failed")):
        start(gallery())
        session = next(iter(main.session_mgr._sessions.values()))
        assert drop() == 0  # still starting
        session.status = "running"
        assert drop() == 0
        lose()
        assert drop() == 1 and main.session_mgr._sessions == {}


def test_leftover_pods_from_a_previous_run_are_deleted(gallery, cluster):
    start(gallery())
    main.session_mgr._sessions.clear()
    gallery().portal.call(main.session_mgr.delete_leftover_pods)
    assert cluster.pods == {}


def test_pages_render(gallery):
    browser = gallery()
    for url in ("/", "/healthz", "/notebook/demo-analysis", "/notebook/demo-analysis?preview=1",
                "/api/notebooks", "/api/notebooks/demo-analysis/preview"):
        assert browser.get(url).status_code == 200, url
    assert browser.get("/notebook/nope").status_code == 404
    # Controls the scripts depend on, passed through the shared navbar.
    assert 'id="search-input"' in browser.get("/").text
    page = browser.get("/notebook/demo-analysis").text
    for control in ("btn-run-all", "btn-interrupt", "status-label"):
        assert f'id="{control}"' in page
