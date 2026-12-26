"""``MistakeCompiler``: projects a ``Mistake`` KnowledgeItem into a ``Page``.

Section plan:

======================  =======================================================
Section                 Source
======================  =======================================================
What Happened           ``Mistake.notes`` (inherited free text), falling back
                        to a templated sentence from ``category`` and how
                        often it was made when ``notes`` is empty -- always
                        present, since both are always known (see
                        ``handbook.evolution.stats.times_made``)
Root Cause              ``Mistake.cause``
Prevention              ``Mistake.prevention``
Notes                   ``KnowledgeItem.extra_notes``
Related Problems        ``Mistake.related_problems`` merged with every
                        ``Problem.mistakes`` backlink (graph)
Related Algorithms      ``Mistake.related_algorithms`` (graph -- covers both
                        ``Algorithm`` and ``Pattern`` targets, since the
                        underlying relation is resolved by title/slug, not
                        by target kind)
Prerequisites           ``KnowledgeItem.prerequisites`` (graph)
See Also                ``KnowledgeItem.related_items``, both ways (graph)
======================  =======================================================

The default memory anchor prefers "Prevention" (the same section
``examples/mistake_page.json`` anchors its own hand-authored cue to),
falling back to "Root Cause" and then "What Happened" -- the one
section every ``Mistake`` is guaranteed to have, however sparse.
"""

from __future__ import annotations

from handbook.evolution.stats import review_status, times_made
from handbook.learning.compiler.base import Compiler
from handbook.learning.compiler.context import CompilationContext
from handbook.learning.compiler.helpers import (
    base_metadata,
    build_page,
    first_sentence,
    learning_history_section,
    merge_pairs,
    notes_section,
    pick_anchor,
    plain_text_block,
    prerequisites_section,
    related_pairs,
    related_section,
    sections_with_optional_anchor,
    see_also_section,
    typed_blocks,
    typed_callout,
)
from handbook.learning.compiler.result import CompilationResult
from handbook.learning.enums import CalloutKind
from handbook.models.mistake import Mistake


class MistakeCompiler(Compiler[Mistake]):
    item_type = Mistake

    def compile(self, item: Mistake, context: CompilationContext) -> CompilationResult:
        warnings: list[str] = []
        specs = []
        times = max(item.occurrences, times_made(item, context.graph))

        happened = typed_blocks(context, item, "block:what-happened", item.notes)
        if not happened:
            fallback = _what_happened_text(item, times)
            happened = (plain_text_block(item, "block:what-happened", fallback),)
            warnings.append("notes is empty; What Happened used a templated fallback.")
        happened_block = happened[0]
        specs.append(("what-happened", "What Happened", happened))

        cause_callout = None
        if item.cause.strip():
            cause_callout = typed_callout(
                context,
                item,
                "block:root-cause",
                kind=CalloutKind.PITFALL,
                title="Root Cause",
                texts=[item.cause],
            )
            specs.append(("root-cause", "Root Cause", (cause_callout,)))
        else:
            warnings.append("cause is empty; Root Cause section omitted.")

        prevention_callout = None
        if item.prevention.strip():
            prevention_callout = typed_callout(
                context,
                item,
                "block:prevention",
                kind=CalloutKind.TIP,
                title="Prevention",
                texts=[item.prevention],
            )
            specs.append(("prevention", "Prevention", (prevention_callout,)))
        else:
            warnings.append("prevention is empty; Prevention section omitted.")

        anchor = pick_anchor(
            (
                "prevention",
                prevention_callout.id if prevention_callout else None,
                f"How do you prevent {item.title} from recurring?",
            ),
            (
                "root-cause",
                cause_callout.id if cause_callout else None,
                f"What causes {item.title}?",
            ),
            ("what-happened", happened_block.id, f"What happened in {item.title}?"),
        )
        status = review_status(item, context.evolution)
        sections = sections_with_optional_anchor(item, specs, anchor, status=status)

        notes = notes_section(context, item, item.extra_notes)
        if notes is not None:
            sections.append(notes)

        related_problems = merge_pairs(
            related_pairs(
                context, item, field_name="related_problems", direction="out"
            ),
            related_pairs(
                context,
                item,
                field_name="mistakes",
                direction="in",
                other_kind="problem",
            ),
        )
        related_problems_section = related_section(
            item, "related-problems", "Related Problems", related_problems
        )
        if related_problems_section is not None:
            sections.append(related_problems_section)
        else:
            warnings.append("no related problems found in the graph.")

        related_algorithms = related_pairs(
            context, item, field_name="related_algorithms", direction="out"
        )
        related_algorithms_section = related_section(
            item, "related-algorithms", "Related Algorithms", related_algorithms
        )
        if related_algorithms_section is not None:
            sections.append(related_algorithms_section)
        else:
            warnings.append("no related algorithms found in the graph.")

        prerequisites = prerequisites_section(context, item)
        if prerequisites is not None:
            sections.append(prerequisites)
        else:
            warnings.append("no prerequisites recorded in the graph.")

        see_also = see_also_section(context, item)
        if see_also is not None:
            sections.append(see_also)

        history = learning_history_section(context, item)
        if history is not None:
            sections.append(history)

        summary = _summary(item, times)
        metadata = base_metadata(item, source_kind=item.kind, summary=summary)
        page = build_page(item, metadata, sections)
        return CompilationResult(item=item, page=page, warnings=warnings)


def _what_happened_text(item: Mistake, times: int) -> str:
    plural = "time" if times == 1 else "times"
    return f"{item.category.value}, recorded {times} {plural}."


def _summary(item: Mistake, times: int) -> str:
    if item.cause.strip():
        return first_sentence(item.cause)
    return f"{item.category.value} -- recorded {times}x."
