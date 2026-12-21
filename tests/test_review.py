from conftest import scan
from swipetune.core.statistics import StatisticsManager


def _setup(p, music):
    p.library.add_directory(str(music))
    scan(p)


def test_review_decisions_and_queue(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    total = p.review.remaining()
    assert total == 6
    a = p.review.decide("keep")
    b = p.review.decide("delete")
    c = p.review.decide("skip")
    assert p.review.remaining() == total - 3
    assert p.library.track(a.track.id).status == "keep"
    assert p.library.track(b.track.id).status == "delete"
    assert p.library.track(c.track.id).status == "skip"
    assert p.review.session_counts() == {"keep": 1, "delete": 1, "skip": 1}
    # nothing on disk changed
    assel = p.library.track(b.track.id)
    import os

    assert os.path.exists(assel.path)


def test_undo_restores_status_and_returns_card(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    first = p.review.decide("delete")
    second = p.review.decide("keep")
    out = p.review.undo()
    assert out.returned_track_id == second.track.id and out.action == "keep"
    assert p.review.current().id == second.track.id
    assert p.library.track(second.track.id).status == "pending"
    out = p.review.undo()
    assert out.returned_track_id == first.track.id and out.action == "delete"
    assert p.library.track(first.track.id).status == "pending"
    assert p.review.undo() is None


def test_undo_survives_restart(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    d = p.review.decide("delete")
    # simulate a restart: new managers on the same database
    from swipetune.review.review_manager import ReviewManager

    r2 = ReviewManager(p.db, p.decisions, p.undo, p.sessions, p.library)
    assert r2.resume_session() is not None
    assert d.track.id not in [t.id for t in [r2.current()] + r2.upcoming(10)]
    out = r2.undo()
    assert out.returned_track_id == d.track.id


def test_resume_never_repeats_reviewed_songs(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending_skipped", shuffle=True)
    seen = set()
    for _ in range(3):
        o = p.review.decide("skip")
        seen.add(o.track.id)
    from swipetune.review.review_manager import ReviewManager

    r2 = ReviewManager(p.db, p.decisions, p.undo, p.sessions, p.library)
    r2.resume_session()
    upcoming = {t.id for t in [r2.current()] + r2.upcoming(10) if t}
    assert not (upcoming & seen)
    assert r2.remaining() == 3


def test_revisit_skipped_mode(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    skipped = {p.review.decide("skip").track.id for _ in range(2)}
    p.review.start_session("skipped")
    assert p.review.remaining() == 2
    assert {p.review.current().id} <= skipped
    p.review.decide("keep")
    p.review.decide("skip")  # skipping again still counts as handled in this session
    assert p.review.remaining() == 0


def test_shuffle_is_stable_for_a_session(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    s = p.review.start_session("pending", shuffle=True)
    order1 = [p.review.current().id] + [t.id for t in p.review.upcoming(10)]
    p.review.refresh()
    order2 = [p.review.current().id] + [t.id for t in p.review.upcoming(10)]
    assert order1 == order2 and s.shuffle


def test_bulk_change_is_one_undo_step(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    ids = [t.id for t in p.library.query(__import__("swipetune.music.library_manager", fromlist=["x"]).LibraryFilter())]
    p.decisions.set_status(ids[:4], "delete", "library")
    assert sum(1 for i in ids if p.library.track(i).status == "delete") == 4
    out = p.review.undo()
    assert len(out.result.reverted) == 4
    assert all(p.library.track(i).status == "pending" for i in ids)


def test_enqueue_front(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    last = p.review.upcoming(10)[-1]
    p.review.enqueue_front(last.id)
    assert p.review.current().id == last.id


def test_statistics(ctx_parts, music):
    p = ctx_parts
    _setup(p, music)
    p.review.start_session("pending")
    p.review.decide("keep")
    d = p.review.decide("delete")
    st = StatisticsManager(p.db)
    o = st.overall()
    assert o.total == 6 and o.reviewed == 2 and o.remaining == 4
    assert o.potential_savings == d.track.size
    s = st.session(p.review.session.id, p.review.remaining())
    assert (s.keep, s.delete, s.skip, s.remaining) == (1, 1, 0, 4)
