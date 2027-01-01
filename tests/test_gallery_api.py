"""Gallery filters, ordering, pagination, per-group isolation and API validation."""

from __future__ import annotations

from yearbook.models import Media


def _captions(payload):
    return [item["caption"] for item in payload["items"]]


def test_filters_return_the_right_media(client, group, make_group, make_photo, make_video):
    other = make_group("Hostel 204")
    make_photo(group, caption="Funny one", category="funny", captured_at="2026-03-01")
    make_photo(group, caption="Special one", category="special", captured_at="2026-04-01")
    make_photo(group, caption="Unforgettable one", category="unforgettable", captured_at="2026-05-01")
    make_photo(group, caption="Everyday one", category="general", captured_at="2026-06-01")
    make_video(group, caption="Video one", category="funny", captured_at="2026-07-01")
    make_photo(other, caption="Other group secret", category="funny")

    base = f"/api/groups/{group.slug}/memories"

    all_items = client.get(base).get_json()
    assert all_items["ok"] is True
    # MEMORIES_PER_PAGE is 3 in tests; newest captured first; never leaks the other group.
    assert _captions(all_items) == ["Video one", "Everyday one", "Unforgettable one"]
    assert all_items["pagination"]["total"] == 5
    assert all_items["pagination"]["pages"] == 2
    assert all_items["pagination"]["has_next"] is True
    assert all_items["pagination"]["next_page"] == 2

    page_two = client.get(base, query_string={"page": 2}).get_json()
    assert _captions(page_two) == ["Special one", "Funny one"]
    assert page_two["pagination"]["has_next"] is False
    assert page_two["pagination"]["has_prev"] is True

    full = client.get(base, query_string={"per_page": 24}).get_json()
    assert _captions(full) == [
        "Video one",
        "Everyday one",
        "Unforgettable one",
        "Special one",
        "Funny one",
    ]
    assert full["pagination"]["pages"] == 1

    assert _captions(client.get(base, query_string={"filter": "photographs", "per_page": 24}).get_json()) == [
        "Everyday one",
        "Unforgettable one",
        "Special one",
        "Funny one",
    ]
    assert _captions(client.get(base, query_string={"filter": "videos"}).get_json()) == ["Video one"]
    assert _captions(client.get(base, query_string={"filter": "funny"}).get_json()) == [
        "Video one",
        "Funny one",
    ]
    assert _captions(client.get(base, query_string={"filter": "special"}).get_json()) == ["Special one"]
    assert _captions(client.get(base, query_string={"filter": "unforgettable"}).get_json()) == [
        "Unforgettable one"
    ]


def test_empty_group_and_empty_filter(client, group, make_group, make_photo):
    base = f"/api/groups/{group.slug}/memories"
    empty = client.get(base).get_json()
    assert empty["items"] == [] and empty["pagination"]["total"] == 0 and empty["pagination"]["pages"] == 0

    other = make_group("Sunday Riders")
    make_photo(other, caption="Only a photo", category="general")
    only_photo = client.get(f"/api/groups/{other.slug}/memories", query_string={"filter": "videos"}).get_json()
    assert only_photo["items"] == [] and only_photo["pagination"]["total"] == 0


def test_unknown_filter_is_rejected(client, group):
    response = client.get(f"/api/groups/{group.slug}/memories", query_string={"filter": "nonsense"})
    assert response.status_code == 400
    assert response.get_json() == {"ok": False, "error": "Unknown filter."}


def test_page_and_per_page_are_clamped(client, group, make_photo):
    for index in range(5):
        make_photo(group, caption=f"Frame {index}", captured_at=f"2026-01-0{index + 1}")
    base = f"/api/groups/{group.slug}/memories"

    negative = client.get(base, query_string={"page": -3, "per_page": 999}).get_json()
    assert negative["pagination"]["page"] == 1
    assert negative["pagination"]["per_page"] == client.application.config["MAX_PAGE_SIZE"]
    assert len(negative["items"]) == 5

    junk = client.get(base, query_string={"page": "abc", "per_page": "xyz"}).get_json()
    assert junk["pagination"]["page"] == 1
    assert junk["pagination"]["per_page"] == client.application.config["MEMORIES_PER_PAGE"]

    # Zero / negative per_page clamp to a single item rather than crashing.
    zero = client.get(base, query_string={"per_page": 0}).get_json()
    assert zero["pagination"]["per_page"] == 1
    assert len(zero["items"]) == 1


def test_serialized_payload_shape(client, group, make_photo, make_video):
    photo = make_photo(group, caption="A photo", category="special", captured_at="2026-05-04")
    video = make_video(group, caption="A film", category="funny", captured_at="2026-06-07")
    payload = client.get(f"/api/groups/{group.slug}/memories", query_string={"per_page": 24}).get_json()
    by_id = {item["id"]: item for item in payload["items"]}

    photo_item = by_id[photo.id]
    assert set(photo_item) >= {
        "id", "group_id", "media_type", "caption", "category", "category_label",
        "captured_at", "date_label", "date_long", "width", "height", "aspect_ratio",
        "duration", "duration_label", "has_thumbnail", "thumb_url", "created_at",
        "display_url", "stream_url", "poster_url", "original_url",
    }
    assert photo_item["category_label"] == "Special Days"
    assert photo_item["date_label"] == "04.05.2026"
    assert photo_item["media_type"] == "photo"
    assert photo_item["stream_url"] is None and photo_item["display_url"]
    assert photo_item["duration_label"] == ""

    video_item = by_id[video.id]
    assert video_item["media_type"] == "video"
    assert video_item["duration_label"].startswith("0:0")
    assert video_item["stream_url"] and video_item["poster_url"]
    assert video_item["display_url"] is None and video_item["original_url"] is None
    # No filesystem paths or private fields leak through the API.
    assert "filename" not in video_item and "password_hash" not in video_item


def test_gallery_page_renders_initial_items_and_filter_state(client, group, make_photo):
    for index in range(5):
        make_photo(group, caption=f"Memory number {index}", category="funny" if index % 2 else "special")
    html = client.get(f"/g/{group.slug}/memories").get_data(as_text=True)
    # Server-rendered first page (MEMORIES_PER_PAGE=3 in tests) for no-JS + SEO.
    assert html.count("memory-card") >= 3
    assert "data-masonry" in html and 'data-filter="all"' in html
    assert 'data-api-url="/api/groups/' in html

    filtered = client.get(f"/g/{group.slug}/memories?filter=funny").get_data(as_text=True)
    assert 'data-filter="funny"' in filtered
    assert 'aria-current="true"' in filtered
    assert "Memory number 3" in filtered

    # Unknown filter on the HTML page falls back to "all" rather than erroring.
    assert client.get(f"/g/{group.slug}/memories?filter=junk").status_code == 200


def test_gallery_clamps_out_of_range_page(client, group, make_photo):
    for index in range(4):
        make_photo(group, caption=f"Frame {index}")
    response = client.get(f"/g/{group.slug}/memories?page=99")
    assert response.status_code == 200


def test_group_isolation_between_two_groups(client, make_group, make_photo):
    first = make_group("First Group")
    second = make_group("Second Group")
    make_photo(first, caption="First caption")
    make_photo(second, caption="Second caption")
    first_items = client.get(f"/api/groups/{first.slug}/memories").get_json()["items"]
    second_items = client.get(f"/api/groups/{second.slug}/memories").get_json()["items"]
    assert [i["caption"] for i in first_items] == ["First caption"]
    assert [i["caption"] for i in second_items] == ["Second caption"]
    assert all(i["group_id"] == first.id for i in first_items)
    assert all(i["group_id"] == second.id for i in second_items)
