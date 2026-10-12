"""Tags: the fixed grid of stoplight facts shown on every card."""

from collections.abc import Mapping, Sequence

from lodging_finder.score import BUILTIN_LABELS
from lodging_finder.spec import MAX_TAGS, Spec


def factor_label(spec: Spec, factor_id: str) -> str:
    """Return the display label for a built-in factor or a criterion id.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    factor_id : str
        Built-in factor name or criterion id.

    Returns
    -------
    str
        The label, or the id itself when nothing matches.
    """
    if factor_id in BUILTIN_LABELS:
        return BUILTIN_LABELS[factor_id]
    for criterion in spec.criteria:
        if criterion.id == factor_id:
            return criterion.label
    return factor_id


def choose_tags(
    spec: Spec,
    swaps: Mapping[str, str] | None = None,
    order: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """Apply the traveler's tag swaps and ordering to the proposed tags.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    swaps : mapping, optional
        Tag id to remove mapped to the qualifying id that replaces it.
    order : sequence of str, optional
        The final order, which must name exactly the resulting tags.

    Returns
    -------
    tuple of str
        At most eight tag ids.

    Raises
    ------
    ValueError
        If a swap names a tag not shown, a replacement that does not qualify, or
        an order that is not a permutation of the result.
    """
    eligible = {name for name, _ in spec.tag_candidates()}
    current = list(spec.tags)
    for out, replacement in (swaps or {}).items():
        if out not in current:
            raise ValueError(f"{out!r} is not one of the current tags")
        if replacement not in eligible:
            raise ValueError(f"{replacement!r} does not qualify for a tag")
        if replacement in current:
            raise ValueError(f"{replacement!r} is already a tag")
        current[current.index(out)] = replacement
    if order is not None:
        if sorted(order) != sorted(current):
            raise ValueError("the order must name exactly the chosen tags")
        current = list(order)
    if len(current) > MAX_TAGS:
        raise ValueError(f"at most {MAX_TAGS} tags")
    return tuple(current)
