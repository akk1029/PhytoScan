"""Notes on scans: who reads, writes, edits, deletes and reports them."""

import json

import pytest

from tests.conftest import PASSWORD, signup
from tests.test_community import confirm_email, make_staff, post_scan, share


@pytest.fixture
def world(make_app):
    """Owner Ana with a shared scan, and Ben, both confirmed."""
    app = make_app(AUTO_HIDE_REPORTS=2)
    ana, ben = app.test_client(), app.test_client()
    signup(ana, email="ana@example.com", name="Ana")
    signup(ben, email="ben@example.com", name="Ben")
    confirm_email(app, "ana@example.com")
    confirm_email(app, "ben@example.com")
    sid = post_scan(ana)["scan_id"]
    share(ana, sid)
    return app, ana, ben, sid


def add(client, sid, body, visibility="public"):
    return client.post(f"/scans/{sid}/notes", json={"body": body, "visibility": visibility})


def bodies(client, sid):
    return [n["body"] for n in client.get(f"/scans/{sid}/notes").get_json()["notes"]]


def test_private_notes_only_for_the_owner(world):
    app, ana, ben, sid = world
    assert add(ana, sid, "Sprayed on Monday", "private").status_code == 201
    assert add(ana, sid, "Field 3, north corner").status_code == 201
    assert bodies(ana, sid) == ["Sprayed on Monday", "Field 3, north corner"]
    assert bodies(ben, sid) == ["Field 3, north corner"]


def test_others_write_public_notes_on_shared_scans_only(world):
    app, ana, ben, sid = world
    r = add(ben, sid, "Looks like BLB to me too; drain the field.")
    assert r.status_code == 201
    note = r.get_json()["note"]
    assert note["author"]["display_name"] == "Ben" and note["visibility"] == "public"
    assert add(ben, sid, "secret", "private").status_code == 403
    share(ana, sid, "private")
    assert add(ben, sid, "still here?").status_code == 404
    assert ben.get(f"/scans/{sid}/notes").status_code == 404
    # The owner still sees Ben's note on their now-private scan.
    assert "Looks like BLB to me too; drain the field." in bodies(ana, sid)


def test_writing_on_others_scans_needs_confirmed_email(world):
    app, ana, ben, sid = world
    cy = app.test_client()
    signup(cy, email="cy@example.com")
    r = add(cy, sid, "hello")
    assert r.status_code == 403 and r.get_json()["error"] == "email_unverified"
    assert cy.get(f"/scans/{sid}/notes").get_json()["needs_confirmed_email"] is True


def test_note_validation(world):
    app, ana, ben, sid = world
    assert add(ana, sid, "   ").get_json()["error"] == "empty_note"
    assert add(ana, sid, "x" * 2001).get_json()["error"] == "note_too_long"


def test_edit_and_delete_rules(world):
    app, ana, ben, sid = world
    nid = add(ben, sid, "first version").get_json()["note"]["id"]
    assert ana.patch(f"/notes/{nid}", json={"body": "hacked"}).status_code == 403     # not the author
    r = ben.patch(f"/notes/{nid}", json={"body": "second version"})
    assert r.get_json()["note"]["body"] == "second version" and r.get_json()["note"]["edited_at"]
    assert ben.patch(f"/notes/{nid}", json={"visibility": "private"}).status_code == 403
    cy = app.test_client()
    signup(cy, email="cy@example.com")
    assert cy.delete(f"/notes/{nid}").status_code == 403
    assert ana.delete(f"/notes/{nid}").status_code == 200          # the scan owner may remove it
    assert bodies(ben, sid) == []


def test_reported_note_hides_and_moderator_restores(world):
    app, ana, ben, sid = world
    nid = add(ben, sid, "Buy my miracle spray at example.com").get_json()["note"]["id"]
    assert ben.post(f"/notes/{nid}/report", json={"reason": "spam"}).status_code == 404   # own note
    assert ana.post(f"/notes/{nid}/report", json={"reason": "spam"}).status_code == 200
    # The same person may report the scan itself as well.
    cy = app.test_client()
    signup(cy, email="cy@example.com")
    assert cy.post(f"/scans/{sid}/report", json={"reason": "other"}).status_code == 200
    assert cy.post(f"/notes/{nid}/report", json={"reason": "spam"}).status_code == 200

    # Two reports (AUTO_HIDE_REPORTS=2) hide the note but not the scan.
    assert bodies(ana, sid) == []
    assert bodies(ben, sid) == ["Buy my miracle spray at example.com"]   # the author still sees it
    assert ana.get(f"/scans/{sid}").status_code == 200

    mod = app.test_client()
    signup(mod, email="mod@example.com")
    make_staff(app, "mod@example.com")
    queue = mod.get("/moderation/reports").get_json()["items"]
    kinds = sorted(i["type"] for i in queue)
    assert kinds == ["note", "scan"]
    note_item = next(i for i in queue if i["type"] == "note")
    assert note_item["note"]["id"] == nid and len(note_item["reports"]) == 2
    assert mod.post(f"/moderation/notes/{nid}", json={"action": "keep"}).get_json()["hidden"] is False
    assert bodies(ana, sid) == ["Buy my miracle spray at example.com"]
    # Deciding the note leaves the scan's own report open.
    assert [i["type"] for i in mod.get("/moderation/reports").get_json()["items"]] == ["scan"]


def test_feed_counts_visible_public_notes(world):
    app, ana, ben, sid = world
    add(ana, sid, "private one", "private")
    add(ana, sid, "public one")
    add(ben, sid, "another public one")
    card = ben.get("/feed").get_json()["items"][0]
    assert card["notes_count"] == 2


def test_notes_exported_and_deleted_with_the_account(world):
    app, ana, ben, sid = world
    add(ben, sid, "my note")
    data = json.loads(ben.get("/account/export").data)
    assert [n["body"] for n in data["notes"]] == ["my note"]
    assert ben.post("/account/delete", json={"password": PASSWORD}).status_code == 200
    assert bodies(ana, sid) == []
