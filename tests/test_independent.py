"""Compares the maths with SciPy, NumPy and Python's statistics module on random problems."""

import statistics

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from scipy import optimize, stats

from redpencil.engine import calculate

settings.register_profile("independent", max_examples=80, deadline=None)
settings.load_profile("independent")
near = lambda a, b: a == pytest.approx(b, rel=1e-6, abs=2e-6)  # noqa: E731
small = st.integers(-50, 50)


def run(rule, framework=None, **inputs):
    out = calculate(rule, inputs, framework)
    assert out["status"] == "ok", out
    return out["result"]


@given(st.integers(1, 40), st.integers(0, 100), st.integers(0, 40))
def test_binomial(n, percent, x):
    r = run("probability.binomial", trials=n, success_probability=percent / 100, x=x)
    d = stats.binom(n, percent / 100)
    assert near(r["exactly"], d.pmf(x)) and near(r["at_most"], d.cdf(x)) and near(r["at_least"], d.sf(x - 1))


@given(st.integers(1, 60), st.data())
def test_hypergeometric(size, data):
    good, draws, x = (data.draw(st.integers(lo, size)) for lo in (0, 1, 0))
    d = stats.hypergeom(size, good, draws)
    r = run("probability.hypergeometric", population=size, successes=good, draws=draws, x=x)
    assert near(r["exactly"], d.pmf(x)) and near(r["at_most"], d.cdf(x)) and near(r["variance"], d.var() if size > 1 else 0)


@given(st.integers(1, 300), st.integers(0, 60))
def test_poisson(tenths, x):
    d = stats.poisson(tenths / 10)
    r = run("probability.poisson", mean=tenths / 10, x=x)
    assert near(r["exactly"], d.pmf(x)) and near(r["more_than"], d.sf(x))


@given(small, st.integers(1, 30), small, st.integers(0, 60), st.integers(1, 99))
def test_normal(mean, sd, low, width, percent):
    d = stats.norm(mean, sd)
    r = run("probability.normal", mean=mean, standard_deviation=sd, x_from=low, x_to=low + width, probability_below=percent / 100)
    assert near(r["probability"], d.cdf(low + width) - d.cdf(low))
    assert near(r["value_for_probability"], d.ppf(percent / 100))


@given(st.lists(small, min_size=2, max_size=30))
def test_describe(xs):
    r = run("stats.describe", data=xs)
    assert near(r["mean"], statistics.fmean(xs)) and near(r["median"], statistics.median(xs))
    assert near(r["population_sd"], statistics.pstdev(xs)) and near(r["sample_variance"], statistics.variance(xs))
    for method in ("exclusive", "inclusive"):
        r = run("stats.describe", data=xs, quartile_method=method)
        if len(xs) > 2:  # below that, the textbook position falls outside the data
            q = statistics.quantiles(xs, n=4, method=method)
            assert near(r["lower_quartile"], q[0]) and near(r["upper_quartile"], q[2])


@given(st.lists(st.tuples(small, small), min_size=3, max_size=20))
def test_regression_and_rank_correlation(pairs):
    xs, ys = zip(*pairs)
    assume(len(set(xs)) > 1 and len(set(ys)) > 1)
    points = [{"x": x, "y": y} for x, y in pairs]
    fit, r = stats.linregress(xs, ys), run("stats.regression", points=points)
    assert near(r["slope"], fit.slope) and near(r["intercept"], fit.intercept) and near(r["correlation"], fit.rvalue)
    assert near(run("stats.rank_correlation", points=points)["rank_correlation"], stats.spearmanr(xs, ys).statistic)


coef = st.integers(0, 9)


@given(
    st.tuples(coef, coef),
    st.sampled_from(["maximise", "minimise"]),
    st.lists(st.tuples(coef, coef, st.sampled_from(["<=", ">="]), st.integers(0, 60)), min_size=1, max_size=5),
)
def test_linear_programme(objective, goal, rows):
    assume(all(a or b for a, b, *_ in rows))
    sign = -1 if goal == "maximise" else 1
    a = [[x, y] if s == "<=" else [-x, -y] for x, y, s, _ in rows]
    b = [lim if s == "<=" else -lim for *_, s, lim in rows]
    want = optimize.linprog([sign * v for v in objective], A_ub=a, b_ub=b, method="highs")
    out = calculate(
        "lp.two_variable",
        {
            "objective": {"x": objective[0], "y": objective[1]},
            "goal": goal,
            "constraints": [{"x": x, "y": y, "sense": s, "limit": lim} for x, y, s, lim in rows],
        },
    )
    if want.status == 0:
        assert out["status"] == "ok" and near(out["result"]["objective"], sign * want.fun)
    else:
        assert out["status"] == "no_solution"


@given(st.lists(st.integers(-1000, 1000), min_size=2, max_size=9))
def test_every_irr_is_found(flows):
    assume(flows[0] and flows[-1] and any(a * b < 0 for a in flows for b in flows))
    out = calculate("appraisal.irr", {"cash_flows": flows})
    roots = np.roots(flows[::-1])  # lowest power first, so roots are 1 / (1 + rate)
    real = sorted((1 / x.real - 1) * 100 for x in roots if abs(x.imag) < 1e-9 and x.real > 1e-9)
    # Nearly equal roots are beyond the precision of NumPy, so compare only well-separated ones.
    assume(all(abs(x.imag) < 1e-9 or abs(x.imag) > 1e-3 for x in roots))
    assume(all(b - a > 1e-2 for a, b in zip(real, real[1:])))
    if real:
        assert out["result"]["all_rates_percent"] == pytest.approx(real, rel=1e-5, abs=1e-5)
    else:
        assert out["status"] == "no_solution"


def test_repeated_and_long_irr():
    assert run("appraisal.irr", cash_flows=[-100, 220, -121])["all_rates_percent"] == pytest.approx([10], abs=1e-5)
    monthly = run("appraisal.irr", cash_flows=[-100000] + [1000] * 360)["irr_percent"]
    assert sum(1000 / (1 + monthly / 100) ** k for k in range(1, 361)) == pytest.approx(100000, rel=1e-4)


@given(st.integers(1, 30), st.integers(1, 60), st.integers(1, 5000), st.sampled_from(["end", "start"]))
def test_annuity_equals_the_sum_of_its_payments(rate, n, payment, timing):
    r = run("tvm.annuity", rate_percent_per_period=rate, periods=n, payment=payment, timing=timing)
    first = 0 if timing == "start" else 1
    assert r["present_value"] == pytest.approx(sum(payment / (1 + rate / 100) ** (k + first) for k in range(n)), abs=0.006, rel=1e-9)


@given(
    st.lists(
        st.tuples(st.sampled_from(["purchase", "sale", "purchase_return", "sale_return", "loss"]), st.integers(1, 20), st.integers(1, 9)),
        min_size=1,
        max_size=12,
    ),
    st.sampled_from([("fifo", None), ("lifo", "perpetual"), ("average", "perpetual"), ("average", "periodic"), ("lifo", "periodic")]),
)
def test_inventory_never_loses_cost(moves, how):
    movements = [{"type": t, "units": u} | ({"unit_cost": c} if "purchase" in t else {}) for t, u, c in moves]
    out = calculate("inventory.cost_flow", {"method": how[0], "movements": movements} | ({"system": how[1]} if how[1] else {}), "us_gaap")
    assert out["status"] in ("ok", "invalid_input", "not_covered"), out
    if out["status"] == "ok":
        r = out["result"]
        assert r["closing_inventory"] >= 0 and r["closing_units"] >= 0
        assert round(r["cost_of_sales"] + r["inventory_losses"] + r["closing_inventory"], 2) == r["cost_available"]
