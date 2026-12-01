"""Social tools (ADR-017). Reads are untrusted; the one write publishes a PUBLIC post to the
owner's own Page and only after the owner approves its exact text, each time. The tool queues
the post; the actual send happens in a background job under the lease rules in
apps.social.services.posts."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from apps.approvals.models import Approval
from apps.social import errors as social_errors
from apps.social.models import PostState, SocialAccount, SocialPost
from apps.social.services import content, metrics, posts

from ..services.executor import ToolError
from .base import PERM_SOCIAL_READ, PERM_SOCIAL_WRITE, Tool, ToolContext, ToolInput

MAX_LIST = 20


class ListInput(ToolInput):
    state: str | None = Field(
        default=None, pattern="^(draft|approved|queued|published|failed|uncertain|cancelled)$"
    )
    limit: int = Field(default=10, ge=1, le=MAX_LIST)


class AnalyticsInput(ToolInput):
    days: int = Field(default=30, ge=1, le=90)


class PublishInput(ToolInput):
    text: str = Field(min_length=1, max_length=content.MAX_TEXT, description="Exact post text")
    link: str = Field(default="", max_length=content.MAX_LINK, description="Optional https link")


def _row(post: SocialPost) -> dict[str, Any]:
    return {
        "id": str(post.pk),
        "state": post.state,
        "text": post.text,
        "link": post.link,
        "source": post.source,
        "published_at": post.published_at.isoformat() if post.published_at else None,
        "error_code": post.error_code or None,
    }


def _list(ctx: ToolContext, args: ListInput) -> dict[str, Any]:
    rows = SocialPost.objects.for_owner(ctx.owner)
    if args.state:
        rows = rows.filter(state=args.state)
    return {"posts": [_row(p) for p in rows[: args.limit]]}


def _analytics(ctx: ToolContext, args: AnalyticsInput) -> dict[str, Any]:
    return metrics.summary(ctx.owner, days=args.days)


def _describe(ctx: ToolContext, args: PublishInput) -> str:
    account = SocialAccount.objects.for_owner(ctx.owner).first()
    page = f"'{account.page_name}'" if account and account.is_active else "your Facebook Page"
    link = f" with the link {args.link}" if args.link else ""
    return (
        f"Publish this PUBLIC post on {page}, visible to everyone and not undoable from here: "
        f"'{args.text}'{link}."
    )


def _publish(ctx: ToolContext, args: PublishInput) -> dict[str, Any]:
    approval = Approval.objects.filter(
        owner=ctx.owner, workflow_id=ctx.workflow_id, step__seq=ctx.step_seq
    ).first()
    try:
        post = posts.create_from_approval(
            ctx.owner,
            text=args.text,
            link=args.link,
            request_key=ctx.idempotency_key,
            approval=approval,
        )
    except social_errors.SocialNotConnectedError:
        raise ToolError("social_not_connected", "Connect a Facebook Page first.") from None
    except social_errors.InvalidPostError as exc:
        raise ToolError("invalid_post", str(exc.detail)) from None
    except social_errors.DailyLimitError:
        raise ToolError("daily_post_limit", "The daily post limit has been reached.") from None
    except (social_errors.ContentChangedError, social_errors.ApprovalExpiredError):
        raise ToolError("approval_stale", "The approval no longer matches. Ask again.") from None
    except social_errors.UncertainOutcomeError:
        raise ToolError(
            "outcome_uncertain", "A post has an unknown outcome; check the Page."
        ) from None
    # Queued, not yet sent: the outcome arrives as a notification and in the Social screen.
    return {"post_id": str(post.pk), "state": post.state, "queued": post.state == PostState.QUEUED}


TOOLS: list[Tool] = [
    Tool(
        name="social_list_posts",
        description="The owner's drafts and published posts on their Page, newest first.",
        input_model=ListInput,
        handler=_list,
        permission=PERM_SOCIAL_READ,
        untrusted_result=True,
    ),
    Tool(
        name="social_analytics",
        description="Reactions, comments and shares for recent published posts, with the time "
        "each figure was fetched. Reach and impressions are not available.",
        input_model=AnalyticsInput,
        handler=_analytics,
        permission=PERM_SOCIAL_READ,
        untrusted_result=True,
    ),
    Tool(
        name="social_publish_post",
        description="Publish a public text post (optional https link) on the owner's own "
        "Facebook Page. The owner approves the exact text first. Publishing is queued and the "
        "result is reported later; do not tell the owner it is live.",
        input_model=PublishInput,
        handler=_publish,
        permission=PERM_SOCIAL_WRITE,
        mutating=True,
        sensitive=True,
        describe=_describe,
    ),
]
