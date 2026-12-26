"""``ProblemCompiler``: projects a ``Problem`` KnowledgeItem into a ``Page``.

Section plan:

======================  =======================================================
Section                 Source
======================  =======================================================
Overview                platform / contest / index / rating / source /
                        solved / attempts / time spent -- always present,
                        since ``platform``/``contest``/``index`` are required
                        fields (see ``handbook.models.problem.Problem``)
Approach                ``Problem.notes``
Core Idea               ``Problem.core_idea``
Key Observation         ``Problem.key_observation``
Complexity              ``Problem.complexity``
Implementation Trick    ``Problem.implementation_trick``
Notes                   ``KnowledgeItem.extra_notes``
Contest                 backlink from ``Contest.problems`` (graph) -- only
                        appears once a ``Contest`` note for this problem's
                        contest actually exists; see
                        ``handbook.materialize``
Algorithms Used         ``Problem.algorithms`` (graph)
Patterns Used           ``Problem.patterns`` (graph)
Mistakes                ``Problem.mistakes`` merged with every
                        ``Mistake.related_problems`` backlink (graph), plus
                        a mechanical "N attempts before solving" callout
                        if it took more than one
Prerequisites           ``KnowledgeItem.prerequisites`` (graph)
See Also                ``KnowledgeItem.related_items``, both ways (graph)
======================  =======================================================

The sections from Approach to Notes hold what a person wrote, in the
problem's own note or in its revision note, and none of them appears
until somebody did. Everything requiring actual understanding of a
solution is deliberately left for a human to fill in (see
``handbook.sync.revision_note``); this compiler never fabricates a "Core
Idea" or "Approach" section from nothing.
"""

from __future__ import annotations

from handbook.evolution.stats import review_status
from handbook.learning.compiler.base import Compiler
from handbook.learning.compiler.context import CompilationContext
from handbook.learning.compiler.helpers import (
    base_metadata,
    build_page,
    bulleted_callout,
    learning_history_section,
    linked_list_block,
    merge_pairs,
    plain_section,
    plain_text_block,
    prerequisites_section,
    related_pairs,
    related_section,
    section_with_anchor,
    see_also_section,
    typed_section,
)
from handbook.learning.compiler.result import CompilationResult
from handbook.learning.enums import CalloutKind
from handbook.models.enums import ProblemSource
from handbook.models.problem import Problem


class ProblemCompiler(Compiler[Problem]):
    item_type = Problem

    def compile(self, item: Problem, context: CompilationContext) -> CompilationResult:
        warnings: list[str] = []

        overview_block = plain_text_block(item, "block:overview", _overview_text(item))
        overview_section = section_with_anchor(
            item,
            "overview",
            "Overview",
            (overview_block,),
            prompt_text=f"What signaled the approach for {item.title}?",
            target_id=overview_block.id,
            status=review_status(item, context.evolution),
        )
        sections = [overview_section]

        for qualifier, heading, text in (
            ("approach", "Approach", item.notes),
            ("core-idea", "Core Idea", item.core_idea),
            ("key-observation", "Key Observation", item.key_observation),
            ("complexity", "Complexity", item.complexity),
            ("implementation-trick", "Implementation Trick", item.implementation_trick),
            ("notes", "Notes", item.extra_notes),
        ):
            section = typed_section(context, item, qualifier, heading, text)
            if section is not None:
                sections.append(section)

        contest_pairs = related_pairs(
            context, item, field_name="problems", direction="in", other_kind="contest"
        )
        contest_section = related_section(item, "contest", "Contest", contest_pairs)
        if contest_section is not None:
            sections.append(contest_section)
        else:
            warnings.append("no contest recorded in the graph.")

        algorithms = related_pairs(
            context, item, field_name="algorithms", direction="out"
        )
        algorithms_section = related_section(
            item, "algorithms", "Algorithms Used", algorithms
        )
        if algorithms_section is not None:
            sections.append(algorithms_section)
        else:
            warnings.append("no algorithms recorded in the graph.")

        patterns = related_pairs(context, item, field_name="patterns", direction="out")
        patterns_section = related_section(item, "patterns", "Patterns Used", patterns)
        if patterns_section is not None:
            sections.append(patterns_section)
        else:
            warnings.append("no patterns recorded in the graph.")

        mistake_blocks = []
        tries = _tries(item)
        if tries > 1:
            history = f"{tries} attempts."
            if item.solved:
                history = f"Took {tries} attempts before solving."
            elif item.solved is False:
                history = f"{tries} attempts so far, and not solved yet."
            mistake_blocks.append(
                bulleted_callout(
                    item,
                    "block:attempt-history",
                    kind=CalloutKind.MISTAKE,
                    title="Attempt History",
                    lines=[history],
                )
            )
        mistake_pairs = merge_pairs(
            related_pairs(context, item, field_name="mistakes", direction="out"),
            related_pairs(
                context,
                item,
                field_name="related_problems",
                direction="in",
                other_kind="mistake",
            ),
        )
        if mistake_pairs:
            mistake_blocks.append(
                linked_list_block(item, "block:mistakes:list", mistake_pairs)
            )
        if mistake_blocks:
            sections.append(plain_section(item, "mistakes", "Mistakes", mistake_blocks))
        else:
            warnings.append("no mistakes recorded for this problem.")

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

        difficulty_override = None
        if item.difficulty is None and item.rating is not None:
            difficulty_override = str(item.rating)
        metadata = base_metadata(
            item,
            source_kind=item.kind,
            summary=_summary(item),
            estimated_minutes=item.time_spent_minutes,
            difficulty_override=difficulty_override,
        )
        page = build_page(item, metadata, sections)
        return CompilationResult(item=item, page=page, warnings=warnings)


_UNSAID = "?"
"""The contest and index of a problem somebody wrote down without them."""


def _tries(item: Problem) -> int:
    """How many attempts it took, or has taken so far. ``Problem.attempts``
    also counts what was submitted after it was solved."""
    for number, submission in enumerate(item.submissions, start=1):
        if submission.accepted:
            return number
    return item.attempts


def _overview_text(item: Problem) -> str:
    parts = [item.platform.value]
    if item.contest != _UNSAID:
        parts.append(f"Contest {item.contest}")
    if item.index != _UNSAID:
        parts.append(f"Problem {item.index}")
    if item.rating is not None:
        parts.append(f"rated {item.rating}")
    if item.source is not ProblemSource.OTHER:
        parts.append(f"source: {item.source.value}")

    sentences = [" · ".join(parts) + "."]
    tries = _tries(item)
    if item.solved:
        sentences.append(f"Solved in {tries} attempt(s)." if tries else "Solved.")
    elif item.solved is False:
        so_far = f" ({tries} attempt(s) so far)" if tries else ""
        sentences.append(f"Not yet solved{so_far}.")
    if item.time_spent_minutes is not None:
        sentences.append(f"Time to solve: {item.time_spent_minutes} min.")
    return " ".join(sentences)


def _summary(item: Problem) -> str:
    parts = [item.platform.value]
    parts += [part for part in (item.contest, item.index) if part != _UNSAID]
    if item.rating is not None:
        parts.append(f"({item.rating})")
    return " ".join(parts)
