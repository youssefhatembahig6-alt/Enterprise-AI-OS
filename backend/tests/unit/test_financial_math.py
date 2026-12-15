"""Synthetic examples for financial calculations in verified document answers."""

from decimal import Decimal

import pytest

from app.documents import answers, worked
from tests.unit.test_worked_answers import source


def verify(
    op: str,
    args: list[str],
    result: str,
    sentence: str,
    quote: str | None = None,
    question: str = "Calculate the result.",
) -> worked.Worked:
    calc = {"op": op, "args": args, "result": result}
    done, said = worked.check(calc, sentence, quote or " and ".join(args), question)
    assert said == sentence
    return done


@pytest.mark.parametrize(
    ("op", "args", "result", "sentence", "unit"),
    [
        ("divide", ["11", "40"], "27.5%", "11 divided by 40 is 27.5 percent.", "%"),
        ("divide", ["11", "40"], "0.275", "11 divided by 40 is 0.275.", ""),
        ("divide", ["1", "3"], "33.33%", "1 divided by 3 is 33.3%.", "%"),
        ("divide", ["1", "8"], "0.13", "1 divided by 8 is 0.13.", ""),
        ("divide", ["3", "32"], "9.38%", "3 divided by 32 is 9.38%.", "%"),
        ("divide", ["12 orders", "40 orders"], "30%", "12 orders out of 40 orders is 30%.", "%"),
        ("divide", ["$15", "USD 60"], "25%", "USD 15 is 25% of $60.", "%"),
        ("multiply", ["USD 500", "12%"], "USD 60", "12% of $500 is $60.", "USD"),
        ("multiply", ["25%", "40%"], "10%", "25% times 40% is 10%.", "%"),
        (
            "divide",
            ["EGP 500", "5 orders"],
            "100",
            "EGP 500 over 5 orders is EGP 100 per order.",
            "EGP",
        ),
        ("add", ["$0.10", "$0.20"], "$0.30", "$0.10 plus $0.20 is $0.30.", "USD"),
        (
            "add",
            ["1.2 million USD", "$500"],
            "$1,200,500",
            "USD 1,200,000 + $500 = $1,200,500.",
            "USD",
        ),
        ("add", ["-10", "4"], "-6", "-10 plus 4 is -6.", ""),
        ("subtract", ["USD 8", "USD 10"], "-USD 2", "$8 minus $10 is -$2.", "USD"),
        (
            "subtract",
            ["25%", "20%"],
            "5 pp",
            "The difference between 25% and 20% is 5 percentage points.",
            "pp",
        ),
        (
            "percent_change",
            ["20%", "25%"],
            "25%",
            "Moving from 20% to 25% is relative growth of 25%.",
            "%",
        ),
        ("percent_change", ["$40", "$30"], "-25%", "From $40 to $30 the change was -25%.", "%"),
        ("add", ["5 hours", "5 hours"], "10", "5 hours plus 5 hours equals 10 hours.", "hour"),
    ],
)
def test_grounded_values(op: str, args: list[str], result: str, sentence: str, unit: str) -> None:
    done = verify(op, args, result, sentence)
    assert done.unit == unit
    assert done.percent == (unit == "%")


@pytest.mark.parametrize(
    ("op", "args", "result", "sentence"),
    [
        ("divide", ["11", "40"], "27.5%", "11 divided by 40 is 27.5 dollars."),
        ("divide", ["11", "40"], "27.5%", "11 divided by 40 is 27.5."),
        ("divide", ["11", "40"], "27.5", "11 divided by 40 is 27.5."),
        ("divide", ["11", "40"], "27.5%", "11 divided by 40 is 27.5 percentage points."),
        ("divide", ["11", "40"], "27.5%", "11 divided by 40 is 27.5% dollars."),
        ("divide", ["11", "40"], "27.5%", "11 plus 40 is 27.5%."),
        ("divide", ["11", "40"], "27.5%", "40 divided by 11 is 27.5%."),
        ("divide", ["11", "40"], "0.275", "11 divided by 40 is 0.275%."),
        ("divide", ["1", "3"], "33.37%", "1 divided by 3 is 33.37%."),
        ("divide", ["1", "3"], "33.3%", "1 divided by 3 is 33.30%."),
        ("divide", ["1", "3"], "33.33%", "1 divided by 3 is 33.34%."),
        ("divide", ["1", "3"], "33.33%", "1 divided by 3 is 33%."),
        ("divide", ["1", "10000"], "0.0", "1 divided by 10000 is 0.0."),
        ("divide", ["11", "0"], "0", "11 divided by 0 is 0."),
        ("divide", ["7", "1"], "7", "7 divided by 1."),
        ("subtract", ["25%", "20%"], "5%", "25% minus 20% is 5%."),
        ("subtract", ["25%", "20%"], "5 pp", "25% minus 20% is 5%."),
        ("percent_change", ["20%", "25%"], "25%", "It rose from 20% to 25%."),
        ("percent_change", ["0", "10"], "100%", "0 to 10 is 100%."),
        ("percent_change", ["20", "25"], "25%", "It fell from 20 to 25, a 25% change."),
        ("add", ["$500", "€300"], "$800", "$500 plus €300 is $800."),
        ("add", ["USD 500", "EUR 300"], "800", "500 plus 300 is 800."),
        ("add", ["5 orders", "4 employees"], "9", "5 orders plus 4 employees is 9."),
        ("add", ["5 orders", "4 orders"], "9", "5 orders plus 4 orders is 9 employees."),
        ("add", ["$10", "$20"], "EUR 30", "$10 plus $20 is $30."),
        ("add", ["$10", "$20"], "$30", "$10 plus $20 is €30."),
        ("add", ["$10", "$20"], "$30", "€10 plus $20 is $30."),
        ("add", ["$10", "$20"], "$30", "$10 plus $20 is 30."),
        ("add", ["$10", "$20"], "$30 and $50", "$10 plus $20 is $30."),
        ("subtract", ["$8", "$10"], "$2", "$8 minus $10 is $2."),
        ("multiply", ["$10", "$20"], "$200", "$10 times $20 is $200."),
        ("multiply", ["$500", "12%"], "$6000", "$500 times 12% is $6000."),
        (
            "divide",
            ["USD 500", "5 months"],
            "USD 100",
            "USD 500 over 5 months is USD 100 per order.",
        ),
        ("divide", ["USD 500", "5 months"], "100%", "USD 500 over 5 months is 100%."),
        ("divide", ["USD 500", "€50"], "10", "USD 500 over €50 is 10."),
        ("divide", ["10 hours", "5 orders"], "200%", "10 hours over 5 orders is 200%."),
    ],
)
def test_incorrect_figures_rejected(op: str, args: list[str], result: str, sentence: str) -> None:
    with pytest.raises(worked.NotWorked):
        verify(op, args, result, sentence)


@pytest.mark.parametrize(
    "quote", ["USD 10 and EUR 20", "10% and 20%", "-10 and 20", "10 million and 20"]
)
def test_bare_arguments_cannot_hide_unit_sign_or_scale(quote: str) -> None:
    with pytest.raises(worked.NotWorked):
        verify("add", ["10", "20"], "30", "10 plus 20 is 30.", quote)


def test_do_not_round_twice() -> None:
    # 1.249% rounds to 1.2%, even though the two-place value 1.25% would round to 1.3%.
    done = verify("divide", ["1249", "100000"], "1.2%", "1249 divided by 100000 is 1.2%.")
    assert done.result == Decimal("1.249")
    with pytest.raises(worked.NotWorked):
        verify("divide", ["1249", "100000"], "1.3%", "1249 divided by 100000 is 1.3%.")


FX = "1 EUR = 1.10 USD"
TEXT = f"Using {FX}, USD 500 plus EUR 300 is USD 830."


@pytest.mark.parametrize(
    "rate", ["", "1 USD = 1.10 EUR", "1 EUR = 1.20 USD", FX + " and 1 EUR = 1.12 USD"]
)
def test_fx_rate_must_be_unique_and_quoted(rate: str) -> None:
    with pytest.raises(worked.NotWorked):
        verify(
            "add",
            ["USD 500", "EUR 300"],
            "USD 830",
            TEXT,
            f"USD 500 and EUR 300. {rate}",
            question=FX,
        )


def test_separately_cited_fx_rate_reopens_with_the_amounts() -> None:
    primary = "Costs were USD 500 and EUR 300."
    by_id = {"s1": source(primary), "s2": source(FX, "s2")}
    item = {
        "text": TEXT,
        "quote": primary,
        "cites": ["s1", "s2"],
        "calc": {
            "op": "add",
            "args": ["USD 500", "EUR 300"],
            "result": "USD 830",
            "support": {"s2": FX},
        },
    }
    done = answers._check_worked(item, by_id, "What is the total cost in USD?")
    assert isinstance(done, dict), done
    wf = object.__new__(answers.DocumentAnswerWorkflow)
    answer, sources = wf.build_answer({"sentences": [done]})
    assert answer[0]["citations"] == ["c1", "c2"]
    assert sources["c2"]["quote"] == FX


@pytest.mark.parametrize(
    ("args", "result", "sentence"),
    [
        (["11", "40"], "27.5%", "40/11 = 27.5%."),
        (["25%", "20%"], "125%", "From 20% to 25% is a 125% increase."),
        (["11", "40"], "0.275", "11 divided by 40 is 0.275 widgets."),
    ],
)
def test_misleading_ratio(args: list[str], result: str, sentence: str) -> None:
    with pytest.raises(worked.NotWorked):
        verify("divide", args, result, sentence)


def test_bare_numbers_must_not_merge_different_quantities() -> None:
    with pytest.raises(worked.NotWorked):
        verify(
            "add",
            ["4", "3"],
            "7",
            "4 cartons plus 3 pallets is 7 cartons.",
            "4 cartons and 3 pallets.",
        )
