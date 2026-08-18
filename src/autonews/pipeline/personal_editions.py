"""Build a complete, quota-balanced daily edition for one user.

The global workflow produces a shared high-quality baseline.  This module turns
that baseline plus the wider public candidate pool and explicit subscription
hits into a *complete* personal edition.  It is intentionally pure: fetching,
LLM analysis, and persistence stay in :mod:`autonews.pipeline.workflow`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal, Mapping, Sequence

from autonews.core.models import CandidateItem
from autonews.agents.personalize import personal_score
from autonews.pipeline.scoring import fuzzy_title_pairs, item_keys_from_candidate, normalize_title

PersonalOrigin = Literal["core", "profile", "source", "interest", "explore"]

_EXPLICIT_ORIGINS = {"source", "interest"}
_ORIGIN_PRIORITY: dict[PersonalOrigin, int] = {
    "profile": 0,
    "explore": 1,
    "core": 2,
    "interest": 3,
    "source": 4,
}


@dataclass(slots=True)
class EditionCandidate:
    """One candidate and the user-specific provenance attached to it."""

    item: CandidateItem
    origin: PersonalOrigin = "profile"
    explicit_score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    # Canonical source id/URL or saved-query hash. Explicit quota selection
    # round-robins these keys so one high-volume feed cannot monopolise the day.
    subscription_key: str | None = None


@dataclass(slots=True)
class SelectedEditionItem:
    """A selected item with materialized per-user ranking metadata."""

    item: CandidateItem
    origin: PersonalOrigin
    reasons: list[str]
    personal_score: float


@dataclass(slots=True)
class _MergedCandidate:
    item: CandidateItem
    origins: set[PersonalOrigin] = field(default_factory=set)
    explicit_score: float = 0.0
    reasons: set[str] = field(default_factory=set)
    subscription_keys: set[str] = field(default_factory=set)
    global_rank: int | None = None

    @property
    def is_explicit(self) -> bool:
        return bool(self.origins.intersection(_EXPLICIT_ORIGINS))

    @property
    def strongest_origin(self) -> PersonalOrigin:
        return max(self.origins or {"profile"}, key=_ORIGIN_PRIORITY.__getitem__)


@dataclass(slots=True)
class _CandidateContribution:
    """One occurrence before cross-provider identities are connected."""

    item: CandidateItem
    origin: PersonalOrigin
    explicit_score: float = 0.0
    reasons: tuple[str, ...] = ()
    subscription_key: str | None = None
    global_rank: int | None = None


def _merge_candidates(
    global_items: Sequence[CandidateItem],
    public_candidates: Sequence[CandidateItem],
    explicit_candidates: Sequence[EditionCandidate],
) -> dict[str, _MergedCandidate]:
    contributions = [
        *(
            _CandidateContribution(
                item=item,
                origin="explore" if item.explore else "profile",
                global_rank=rank,
            )
            for rank, item in enumerate(global_items)
        ),
        *(
            _CandidateContribution(
                item=item,
                origin="explore" if item.explore else "profile",
            )
            for item in public_candidates
        ),
        *(
            _CandidateContribution(
                item=candidate.item,
                origin=candidate.origin,
                explicit_score=max(0.0, min(1.0, candidate.explicit_score)),
                reasons=tuple(candidate.reasons),
                subscription_key=candidate.subscription_key,
            )
            for candidate in explicit_candidates
        ),
    ]
    if not contributions:
        return {}

    # Identity matching is transitive.  In particular, a DOI-only public copy
    # and an arXiv-only provider copy must collapse when a third copy carries
    # both identifiers.  Mapping each identifier directly to one mutable group
    # cannot merge the two groups after such a bridge appears, so discover the
    # connected components first.
    parent = list(range(len(contributions)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        # The first occurrence stays the canonical component root.  Besides
        # deterministic output, this preserves the prior global-item pinning
        # semantics when the component contains an editorial-edition copy.
        if left_root < right_root:
            parent[right_root] = left_root
        else:
            parent[left_root] = right_root

    identity_owner: dict[str, int] = {}
    normalized_titles: list[str] = []
    scope_groups: dict[str | None, list[int]] = {}
    public_identity_owner: dict[str, int] = {}
    for index, contribution in enumerate(contributions):
        item_id_key = (
            f"id:private:{contribution.item.private_scope}:{contribution.item.id}"
            if contribution.item.private_scope
            else f"id:{contribution.item.id}"
        )
        identities = {
            item_id_key,
            *item_keys_from_candidate(contribution.item),
        }
        for identity in sorted(identities):
            owner = identity_owner.setdefault(identity, index)
            union(index, owner)

        normalized_titles.append(normalize_title(contribution.item.title))
        scope_groups.setdefault(contribution.item.private_scope, []).append(index)
        if contribution.item.private_scope is None:
            for identity in item_keys_from_candidate(contribution.item):
                public_identity_owner.setdefault(identity, index)

    # A private feed must not fuzzy-match another tenant's content, but an
    # exact URL/title/DOI match to a known public candidate is safe to collapse.
    # This keeps a user's subscribed copy from duplicating an editorial item
    # while preserving the private scope when no public representation exists.
    for index, contribution in enumerate(contributions):
        if contribution.item.private_scope is None:
            continue
        unscoped = contribution.item.model_copy(update={"private_scope": None})
        for identity in item_keys_from_candidate(unscoped):
            owner = public_identity_owner.get(identity)
            if owner is not None:
                union(index, owner)

    # A fuzzy title is not enough to bridge a private tenant feed to public
    # content. Identity keys are scoped too, so feed-specific annotations stay
    # in their own persisted item row.
    for indexes in scope_groups.values():
        scoped_titles = [normalized_titles[index] for index in indexes]
        for local_index, local_previous in fuzzy_title_pairs(scoped_titles):
            union(indexes[local_index], indexes[local_previous])

    components: dict[int, list[_CandidateContribution]] = {}
    for index, contribution in enumerate(contributions):
        components.setdefault(find(index), []).append(contribution)

    merged: dict[str, _MergedCandidate] = {}
    for component in components.values():
        existing: _MergedCandidate | None = None
        for contribution in component:
            if existing is None:
                existing = _MergedCandidate(item=contribution.item)
            elif (
                existing.global_rank is None
                and contribution.item.score.total > existing.item.score.total
            ):
                # Preserve the editorial representation when present;
                # otherwise keep the highest-quality provider representation.
                existing.item = contribution.item

            existing.origins.add(contribution.origin)
            existing.explicit_score = max(
                existing.explicit_score,
                contribution.explicit_score,
            )
            existing.reasons.update(
                reason.strip() for reason in contribution.reasons if reason.strip()
            )
            if contribution.subscription_key:
                existing.subscription_keys.add(contribution.subscription_key)
            if contribution.global_rank is not None:
                existing.global_rank = (
                    contribution.global_rank
                    if existing.global_rank is None
                    else min(existing.global_rank, contribution.global_rank)
                )

        assert existing is not None
        merged[component[0].item.id] = existing
    return merged


def _candidate_score(
    candidate: _MergedCandidate,
    *,
    topic_weights: Mapping[str, float],
    evidence_count: int,
) -> float:
    base = personal_score(
        candidate.item.score.total,
        candidate.item.topic_ids,
        dict(topic_weights),
        evidence_count,
    )
    # An explicit subscription is a stronger statement than an inferred
    # click.  Quotas guarantee representation; this bonus orders competing
    # explicit hits and lets strong subscribed items participate in fill slots.
    explicit_bonus = 0.0
    if candidate.is_explicit:
        explicit_bonus = 0.22 + 0.28 * candidate.explicit_score
    return base + explicit_bonus


def _stable_explore_key(seed: str, item_id: str) -> bytes:
    return sha256(f"{seed}:{item_id}".encode("utf-8")).digest()


def select_personal_edition(
    *,
    global_items: Sequence[CandidateItem],
    public_candidates: Sequence[CandidateItem],
    explicit_candidates: Sequence[EditionCandidate],
    topic_weights: Mapping[str, float],
    feedback_count: int,
    explicit_evidence_count: int,
    limit: int = 30,
    core_slots: int = 8,
    explicit_slots: int = 9,
    explore_slots: int = 3,
    headline_slots: int = 4,
    seed: str = "",
) -> list[SelectedEditionItem]:
    """Select and personally rank one user's complete daily edition.

    Explicit interests count as immediate evidence, so a brand-new user sees
    their stated preference on the first edition instead of waiting for a
    click/like. Quotas decide which items are guaranteed a place; the highest
    scoring non-exploration selections are then promoted into the headline
    prefix. Missing buckets never leave artificial holes: any unused quota is
    filled by the best remaining candidate.
    """

    if limit <= 0:
        return []
    if (
        feedback_count <= 0
        and not explicit_candidates
        and not any(abs(float(value)) > 1e-9 for value in topic_weights.values())
        and global_items
    ):
        # True cold start: everybody begins from the same editorial baseline.
        # This also avoids spending analyst work on wider candidates before the
        # user has expressed any reason to diverge from the public edition.
        baseline: list[SelectedEditionItem] = []
        for rank, item in enumerate(global_items[:limit]):
            if item.explore:
                origin: PersonalOrigin = "explore"
            elif rank < max(0, core_slots):
                origin = "core"
            else:
                origin = "profile"
            baseline.append(
                SelectedEditionItem(
                    item=item,
                    origin=origin,
                    reasons=[],
                    personal_score=float(item.score.total or 0.0),
                )
            )
        return baseline
    merged = _merge_candidates(global_items, public_candidates, explicit_candidates)
    if not merged:
        return []

    evidence_count = max(0, feedback_count) + max(0, explicit_evidence_count) * 3
    scores = {
        item_id: _candidate_score(
            candidate,
            topic_weights=topic_weights,
            evidence_count=evidence_count,
        )
        for item_id, candidate in merged.items()
    }
    selected_ids: list[str] = []
    selected_origins: dict[str, PersonalOrigin] = {}

    def append(item_id: str, bucket: PersonalOrigin = "profile") -> bool:
        if item_id in selected_ids or len(selected_ids) >= limit:
            return False
        selected_ids.append(item_id)
        candidate = merged[item_id]
        selected_origins[item_id] = (
            candidate.strongest_origin if candidate.is_explicit else bucket
        )
        return True

    # 1) Shared editorial core, preserving global editorial order.  A global
    # item that also matches a subscription is still labelled explicit below.
    core_budget = min(max(0, core_slots), limit)
    core_ids = sorted(
        (
            item_id
            for item_id, candidate in merged.items()
            if candidate.global_rank is not None and not candidate.item.explore
        ),
        key=lambda item_id: merged[item_id].global_rank or 0,
    )
    for item_id in core_ids[:core_budget]:
        append(item_id, "core")

    # 2) Strong user-declared subscriptions/saved searches.
    explicit_budget = min(max(0, explicit_slots), max(0, limit - len(selected_ids)))
    explicit_ids = sorted(
        (item_id for item_id, candidate in merged.items() if candidate.is_explicit),
        key=lambda item_id: (-scores[item_id], item_id),
    )
    explicit_added = 0
    by_subscription: dict[str, list[str]] = {}
    ungrouped: list[str] = []
    for item_id in explicit_ids:
        keys = sorted(merged[item_id].subscription_keys)
        if not keys:
            ungrouped.append(item_id)
            continue
        # A cross-matched item needs only one slot; assign it to the currently
        # smallest group for balanced coverage.
        key = min(keys, key=lambda value: (len(by_subscription.get(value, [])), value))
        by_subscription.setdefault(key, []).append(item_id)
    group_keys = sorted(by_subscription)
    depth = 0
    while explicit_added < explicit_budget and group_keys:
        progressed = False
        for key in group_keys:
            group = by_subscription[key]
            if depth >= len(group):
                continue
            progressed = True
            if append(group[depth], merged[group[depth]].strongest_origin):
                explicit_added += 1
            if explicit_added >= explicit_budget:
                break
        if not progressed:
            break
        depth += 1
    for item_id in [*ungrouped, *explicit_ids]:
        if explicit_added >= explicit_budget:
            break
        if append(item_id, merged[item_id].strongest_origin):
            explicit_added += 1

    # Reserve exploration room only when suitable candidates exist.
    explore_ids = [
        item_id
        for item_id, candidate in merged.items()
        if item_id not in selected_ids
        and (candidate.item.explore or "profile" in candidate.origins)
    ]
    explore_budget = min(
        max(0, explore_slots),
        len(explore_ids),
        max(0, limit - len(selected_ids)),
    )
    profile_target = max(0, limit - len(selected_ids) - explore_budget)

    # 3) Profile-ranked public pool and overflow explicit hits.
    ranked_remaining = sorted(
        (item_id for item_id in merged if item_id not in selected_ids),
        key=lambda item_id: (-scores[item_id], item_id),
    )
    profile_added = 0
    for item_id in ranked_remaining:
        if merged[item_id].item.explore:
            continue
        if append(item_id, "profile"):
            profile_added += 1
        if profile_added >= profile_target:
            break

    # 4) Deterministic per-user/day exploration from what remains.
    remaining_explore = [item_id for item_id in explore_ids if item_id not in selected_ids]
    remaining_explore.sort(key=lambda item_id: _stable_explore_key(seed, item_id))
    for item_id in remaining_explore[:explore_budget]:
        append(item_id, "explore")

    # 5) Scarcity fallback: fill every possible slot without duplicating.
    for item_id in ranked_remaining:
        append(item_id, "profile")
    for item_id in sorted(merged):
        append(item_id, "profile")

    selected: list[SelectedEditionItem] = []
    for item_id in selected_ids:
        candidate = merged[item_id]
        selected.append(
            SelectedEditionItem(
                item=candidate.item,
                origin=selected_origins[item_id],
                reasons=sorted(candidate.reasons),
                personal_score=scores[item_id],
            )
        )

    # The quota stages above determine membership and the long-river order.
    # Keeping the shared core as an untouched prefix made the four homepage
    # headlines identical for every user, so promote only that lead window by
    # the same score used during candidate selection. Cold starts already
    # returned the public baseline above. Stable sorting keeps quota order as
    # the tie-break; excluding reserved exploration prevents a random discovery
    # slot from taking over the front page. Everything after the promoted lead
    # keeps its prior relative order, including explicit-source round-robin.
    headline_budget = min(max(0, headline_slots), len(selected))
    headline_candidates = sorted(
        (row for row in selected if row.origin != "explore"),
        key=lambda row: -row.personal_score,
    )
    headlines = headline_candidates[:headline_budget]
    headline_ids = {row.item.id for row in headlines}
    remaining = [row for row in selected if row.item.id not in headline_ids]
    return [*headlines, *remaining]
