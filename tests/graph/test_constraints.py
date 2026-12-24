from marlowe.graph.constraints import Constraint, graph_constraints, link_constraint
from tests.graph.helpers import excludes, exclusive_group, implies


def test_implies_reads_as_a_at_most_b() -> None:
    assert link_constraint(implies("A", "B")).terms == (("A", 1), ("B", -1))
    assert link_constraint(implies("A", "B")).bound == 0


def test_excludes_reads_as_a_plus_b_at_most_one() -> None:
    constraint = link_constraint(excludes("A", "B"))
    assert (constraint.terms, constraint.bound) == ((("A", 1), ("B", 1)), 1)


def test_a_group_is_one_sum_and_its_pairs_add_nothing() -> None:
    group = exclusive_group("A", "B", "C")
    constraints = graph_constraints([excludes("A", "B"), excludes("C", "D")], [group])
    sums = [(c.terms, c.bound) for c in constraints]
    assert sums == [((("A", 1), ("B", 1), ("C", 1)), 1), ((("C", 1), ("D", 1)), 1)]


def test_skips_unverified_and_repeated_links() -> None:
    constraints = graph_constraints(
        [implies("A", "B"), implies("A", "B"), implies("B", "C", verified=False)], []
    )
    assert [c.terms for c in constraints] == [(("A", 1), ("B", -1))]
    assert isinstance(constraints[0], Constraint)
