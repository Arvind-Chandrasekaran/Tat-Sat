import uuid

import pytest
from pydantic import ValidationError

from app.schemas import CreatePostRequest


def test_minimal_post_defaults_to_public_with_no_media():
    post = CreatePostRequest(text="hello")
    assert post.post_user_visibility.value == "public"
    assert post.media_ids == []


def test_text_limit_matches_the_database():
    CreatePostRequest(text="x" * 280)
    with pytest.raises(ValidationError):
        CreatePostRequest(text="x" * 281)


@pytest.mark.parametrize(
    "body",
    [
        {"text": ""},
        {"text": "   \n "},
        {"text": "a\x00b"},
        {"text": "a\ud800"},
        {"text": "a", "long_text": ""},
        {"text": "a", "long_text": "x" * 10_001},
        {"text": "a", "external_link": "javascript:alert(1)"},
        {"text": "a", "external_link": "https://example.com/" + "x" * 2048},
        {"text": "a", "parent_post_id": "not-a-uuid"},
        {"text": "a", "media_ids": ["../../someone-else/file"]},
        {"text": "a", "media_ids": [str(uuid.uuid4()) for _ in range(5)]},
        {"text": "a", "media_ids": ["6f1c1f8e-0000-4000-8000-000000000000"] * 2},
        {"text": "a", "user_id": str(uuid.uuid4())},
    ],
)
def test_rejects_invalid_input(body):
    with pytest.raises(ValidationError):
        CreatePostRequest(**body)
