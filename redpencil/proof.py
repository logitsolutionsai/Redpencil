"""Proves statements about figures, for every value that fits the facts, not only for one example.

`prove` works as a proof assistant does. A search looks for a way to add up the facts so that they give the claim.
Whatever it finds is only a suggestion: `check_proof` multiplies the facts out again, in exact fractions, and accepts
nothing else. An error in the search can therefore lose a proof but never invent one. What has to be trusted is the
first half of this file (reading formulas, polynomial arithmetic and `check_proof`).

The numbers are real numbers. There is no rounding: 0.1 is one tenth.
"""

import ast
import random
import re
import time
from fractions import Fraction

from redpencil.engine import Stop, invalid

MAX_TEXT, MAX_FACTS, MAX_TERMS, MAX_BITS, MAX_DEGREE, SECONDS = 1000, 200, 3000, 20_000, 500, 10
ZERO, ONE = Fraction(0), Fraction(1)
SIGNS = str.maketrans(
    {
        "\u2212": "-",
        "\u2013": "-",
        "\u00d7": "*",
        "\u00b7": "*",
        "\u00f7": "/",
        "\u2264": "<=",
        "\u2265": ">=",
        "\u2260": "!=",
        "$": " ",
        "\u20ac": " ",
        "\u00a3": " ",
    }
)


# --- Reading formulas (trusted) --------------------------------------------------------------------------------------


def parse(text):
    """The syntax tree of a formula or comparison. Only arithmetic gets through: nothing is ever run as code."""
    if not isinstance(text, str) or not text.strip():
        raise invalid("Give the formula as text, such as 'assets == equity + liabilities'.")
    if len(text) > MAX_TEXT:
        raise invalid(f"The formula is longer than {MAX_TEXT} characters.")
    plain = text.translate(SIGNS).replace("^", "**")
    plain = re.sub(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?![\d,])", lambda m: m[0].replace(",", ""), plain)
    plain = re.sub(r"(\d+(?:\.\d+)?|\.\d+)\s*%", r"(\1/100)", plain)
    plain = re.sub(r"(?<![<>=!])=(?!=)", "==", plain)
    plain = " ".join(plain.split())
    if not plain.isascii():
        raise invalid(f"Use plain letters in {text!r}.")
    try:
        tree = ast.parse(plain, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise invalid(f"Cannot read {text!r}. Write names without spaces, such as net_income / equity.") from None
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            written = plain[node.col_offset : node.end_col_offset]
            if not re.fullmatch(r"\d+\.?\d*|\.\d+", written):
                raise invalid(f"{written!r} is not a plain number.")
            node.exact = Fraction(written)
    return tree


def _size(p):
    if (
        len(p) > MAX_TERMS
        or any(c.numerator.bit_length() + c.denominator.bit_length() > MAX_BITS for c in p.values())
        or any(sum(e for _, e in m) > MAX_DEGREE for m in p)
    ):
        raise Stop("too_large", "The formula grows too large to work out exactly.")
    return p


def p_add(a, b, times=ONE):
    out = dict(a)
    for m, c in b.items():
        new = out.get(m, ZERO) + times * c
        if new:
            out[m] = new
        else:
            out.pop(m, None)
    return _size(out)


def p_mul(a, b):
    if len(a) * len(b) > 200_000:
        raise Stop("too_large", "The formula grows too large to work out exactly.")
    out = {}
    for m, c in a.items():
        for n, d in b.items():
            powers = dict(m)
            for v, e in n:
                powers[v] = powers.get(v, 0) + e
            key = tuple(sorted(powers.items()))
            out[key] = out.get(key, ZERO) + c * d
    return _size({m: c for m, c in out.items() if c})


CONST = ()
P_ONE = {CONST: ONE}


def p_const(c):
    return {CONST: Fraction(c)} if c else {}


def value_of(p):
    """The number, if the polynomial is one."""
    return p.get(CONST, ZERO) if all(m == CONST for m in p) else None


def ratio(node, known):
    """A formula as one polynomial over another. known: {name: (top, bottom)} for names that a fact defines."""
    if isinstance(node, ast.Constant):
        return p_const(node.exact), P_ONE
    if isinstance(node, ast.Name):
        return known.get(node.id) or ({((node.id, 1),): ONE}, P_ONE)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        n, d = ratio(node.operand, known)
        return ({m: -c for m, c in n.items()} if isinstance(node.op, ast.USub) else n), d
    if isinstance(node, ast.BinOp):
        (a, b), (c, d) = ratio(node.left, known), ratio(node.right, known)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            sign = ONE if isinstance(node.op, ast.Add) else -ONE
            return (p_add(a, c, sign), b) if b == d else (p_add(p_mul(a, d), p_mul(c, b), sign), p_mul(b, d))
        if isinstance(node.op, ast.Mult):
            return p_mul(a, c), p_mul(b, d)
        if isinstance(node.op, ast.Div):
            if not c:
                raise invalid("Division by zero.")
            return p_mul(a, d), p_mul(b, c)
        if isinstance(node.op, ast.Pow):
            power = value_of(c) if value_of(d) == 1 else None
            if power is None or power.denominator != 1 or abs(power) > 100:
                raise invalid("A power must be a whole number up to 100.")
            if power < 0:
                if not a:
                    raise invalid("Division by zero.")
                a, b = b, a
            top, bottom = P_ONE, P_ONE
            for _ in range(abs(int(power))):
                top, bottom = p_mul(top, a), p_mul(bottom, b)
            return top, bottom
    raise invalid("Only + - * / ** and brackets can be proved about. For min, max or round, use verify_work.")


KINDS = {ast.Eq: "==", ast.GtE: ">=", ast.Gt: ">", ast.LtE: "<=", ast.Lt: "<", ast.NotEq: "!="}


def comparisons(text):
    """[(left, kind, right)] of 'a <= b < c' or 'a > 0 and b > 0'."""
    tree = parse(text)
    out = []
    for part in tree.values if isinstance(tree, ast.BoolOp) and isinstance(tree.op, ast.And) else [tree]:
        if not isinstance(part, ast.Compare) or any(type(o) not in KINDS for o in part.ops):
            raise invalid(f"{text!r} must be a comparison, with ==, <, <=, > or >=.")
        sides = [part.left, *part.comparators]
        out += [(a, KINDS[type(o)], b) for a, o, b in zip(sides, part.ops, sides[1:])]
    return out


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


class System:
    """The facts, each turned into `polynomial kind 0` with kind '==', '>=' or '>'."""

    def __init__(self, facts):
        self.facts = facts
        rows = [(i, *c) for i, text in enumerate(facts) for c in comparisons(text)]
        self.known, self.used, rest = {}, {}, []
        self.conditions = {}
        self.positive = {}
        for i, a, kind, b in rows:  # 'price > 0' tells which way a division by price turns a comparison
            if kind in (">", "<"):
                name, other = (a, b) if kind == ">" else (b, a)
                if isinstance(name, ast.Name) and isinstance(other, ast.Constant):
                    self.positive.setdefault(name.id, i)
        for i, a, kind, b in rows:  # 'margin == profit / sales' defines margin
            for name, other in ((a, b), (b, a)):
                if kind == "==" and isinstance(name, ast.Name) and name.id not in self.known and name.id not in self._reach(other):
                    if any(name.id in self._reach_name(k) for k in self.known):
                        continue  # defined names are filled in at once, so a later definition must not be inside them
                    self.used[name.id] = {i}.union(*(self.used.get(n, set()) for n in _names(other)))
                    self.known[name.id] = self._fill(other)
                    break
            else:
                rest.append((i, a, kind, b))
        self.rows, self.origin = [], [i for i, *_ in rest]
        for i, a, kind, b in rest:
            poly, kind, why = self.normal(a, kind, b, i)
            self.rows.append((poly, kind, why))

    def _reach_name(self, name):
        n, d = self.known[name]
        return {v for p in (n, d) for m in p for v, _ in m}

    def _reach(self, node):
        return set().union(*({n} | (self._reach_name(n) if n in self.known else set()) for n in _names(node)), set())

    def _fill(self, node):
        self.note_divisors(node)
        return ratio(node, self.known)

    def note_divisors(self, node):
        """Every divisor must not be zero. If the facts do not say so, the answer must."""
        for x in ast.walk(node):
            if isinstance(x, ast.BinOp) and isinstance(x.op, (ast.Div, ast.Pow)):
                d = ratio(x.right, self.known)[0] if isinstance(x.op, ast.Div) else P_ONE
                if isinstance(x.op, ast.Pow) and (value_of(ratio(x.right, self.known)[0]) or 0) < 0:
                    d = ratio(x.left, self.known)[0]
                if value_of(d) is None and not self._sign(d)[0]:
                    self.conditions[show(d)] = None

    def _sign(self, d):
        """(1 or -1 if the facts fix the sign of a divisor, else 0; the facts that say so)."""
        why, signs = set(), set()
        for m, c in d.items():  # terms of one sign add up to that sign
            signs.add(1 if c > 0 else -1)
            for v, _e in m:
                if v not in self.positive:
                    return 0, set()  # an even power could still be zero
                why.add(self.positive[v])
        return (signs.pop(), why) if len(signs) == 1 else (0, set())

    def normal(self, a, kind, b, i=None):
        """Turns `a kind b` into `polynomial kind 0`. Also returns the facts used on the way."""
        (n1, d1), (n2, d2) = ratio(a, self.known), ratio(b, self.known)
        why = set().union(*(self.used.get(x, set()) for x in _names(a) | _names(b)), set() if i is None else {i})
        poly = p_add(p_mul(n1, d2), p_mul(n2, d1), -ONE)
        bottom = p_mul(d1, d2)
        self.note_divisors(a)
        self.note_divisors(b)
        if kind in ("<", "<="):
            poly, kind = {m: -c for m, c in poly.items()}, {"<": ">", "<=": ">="}[kind]
        if kind in (">", ">="):
            sign, facts = self._sign(bottom)
            why |= facts
            if sign:
                poly = {m: sign * c for m, c in poly.items()}
            else:  # x/y > 0 exactly when x*y > 0
                poly = p_mul(poly, bottom)
        return poly, kind, why


def show(p):
    """A polynomial in ordinary writing."""
    if not p:
        return "0"
    out = []
    for m, c in sorted(p.items(), key=lambda x: (x[0] == CONST, x[0])):
        name = "*".join(v if e == 1 else f"{v}**{e}" for v, e in m)
        size = abs(c)
        text = name if name and size == 1 else f"{size}*{name}" if name else str(size)
        out.append((" - " if c < 0 else " + ") + text)
    return "".join(out).removeprefix(" + ").replace(" - ", "-", 1) if out[0].startswith(" - ") else "".join(out).removeprefix(" + ")


def _claims(system, text):
    """The claim as a list of (polynomial, kind, facts used). An equality is two claims: >= and <=."""
    out = []
    for a, kind, b in comparisons(text):
        poly, kind, why = system.normal(a, kind, b)
        if kind == "==":
            out += [(poly, ">=", why), ({m: -c for m, c in poly.items()}, ">=", why)]
        else:
            out.append((poly, kind, why))
    return out


def _product(system, picked):
    """The product of facts, with the kind it has. Facts >= 0 may be multiplied; an equality may be multiplied by anything."""
    poly, strict = P_ONE, True
    for x in picked:
        if isinstance(x, str):  # a name, its square, or the square of a difference: (a - b)**2
            square = x.endswith("**2")
            first, _, second = x.removesuffix("**2").strip("()").partition(" - ")
            part = {((first, 1),): ONE} | ({((second, 1),): -ONE} if second else {})
            poly = p_mul(poly, p_mul(part, part) if square else part)
            strict = False
            if not square and not any(isinstance(y, int) and system.rows[y][1] == "==" for y in picked):
                raise invalid("Only an equality can be multiplied by a name.")
        else:
            p, kind, _ = system.rows[x]
            poly, strict = p_mul(poly, p), strict and kind == ">"
            if kind == "!=":
                raise invalid("A != fact cannot be added up.")
    equal = any(isinstance(x, int) and system.rows[x][1] == "==" for x in picked)
    return poly, "==" if equal else ">" if strict else ">="


def check_proof(facts, goal, terms):
    """True only if the facts, multiplied and added as `terms` say, give the goal exactly.

    goal: (polynomial, '>=' or '>'). terms: [(multiplier, [fact rows, or names])]. This is the only judge of a proof.
    """
    system = facts if isinstance(facts, System) else System(facts)
    poly, kind = goal
    left, positive = dict(poly), ZERO
    for times, picked in terms:
        p, k = _product(system, picked)
        if k != "==" and times < 0:
            return False
        if k == ">" and times > 0:
            positive = ONE
        left = p_add(left, p, -times)
    rest = value_of(left)  # what is left must be a plain number that is not negative
    return rest is not None and (rest > 0 or (rest == 0 and (kind == ">=" or positive > 0)))


# --- The search (not trusted) ----------------------------------------------------------------------------------------


def _simplex(rows, right, goal, width, deadline):
    """Maximises goal*x with rows*x = right and x >= 0, in fractions. Returns (state, x)."""
    tab = []
    for row, b in zip(rows, right):
        sign = -1 if b < 0 else 1
        tab.append(({j: sign * v for j, v in row.items() if v}, sign * b))
    basis = [width + i for i in range(len(tab))]
    tab = [[r, b] for r, b in tab]

    def run(cost):
        while True:
            if time.monotonic() > deadline:
                raise Stop("too_large", "This took too long to decide. Use fewer facts or simpler ones.")
            price = {}
            for i, j in enumerate(basis):
                c = cost(j)
                if c:
                    for k, v in tab[i][0].items():
                        price[k] = price.get(k, ZERO) + c * v
            enter = min((k for k in range(width) if k not in inside and cost(k) - price.get(k, ZERO) > 0), default=None)
            if enter is None:
                return True
            options = [(tab[i][1] / tab[i][0][enter], basis[i], i) for i in range(len(tab)) if tab[i][0].get(enter, ZERO) > 0]
            if not options:
                return False
            swap(min(options)[2], enter)

    def swap(i, enter):
        inside.discard(basis[i])
        inside.add(enter)
        row, b = tab[i]
        d = row[enter]
        row = {k: v / d for k, v in row.items()}
        b /= d
        tab[i] = [row, b]
        basis[i] = enter
        for n, line in enumerate(tab):
            f = line[0].get(enter) if n != i else None
            if f:
                for k, v in row.items():
                    new = line[0].get(k, ZERO) - f * v
                    if new:
                        line[0][k] = new
                    else:
                        line[0].pop(k, None)
                line[1] -= f * b

    inside = set(basis)
    run(lambda j: -ONE if j >= width else ZERO)
    if any(basis[i] >= width and tab[i][1] for i in range(len(tab))):
        return "none", None
    for i in range(len(tab) - 1, -1, -1):  # an artificial column left at zero: swap it out, or the row says nothing
        if basis[i] >= width:
            j = min((k for k, v in tab[i][0].items() if k < width and v and k not in inside), default=None)
            if j is None:
                inside.discard(basis[i])
                del tab[i], basis[i]
            else:
                swap(i, j)
    bounded = run(lambda j: goal.get(j, ZERO))
    x = [ZERO] * width
    for i, j in enumerate(basis):
        x[j] = tab[i][1]
    return ("best" if bounded else "unbounded"), x


def _materials(system, extra=()):
    """Everything that may be added up: the facts, and products of facts if something is not linear."""
    out = [[i] for i, (_, kind, _) in enumerate(system.rows) if kind != "!="]
    polys = [p for p, k, _ in system.rows if k != "!="] + list(extra)
    if all(sum(e for _, e in m) <= 1 for p in polys for m in p):
        return out
    names = sorted({v for p in polys for m in p for v, _ in m})
    signed = [i for i, (_, k, _) in enumerate(system.rows) if k in (">", ">=")][:16]
    out += [[i, j] for n, i in enumerate(signed) for j in signed[n:]]
    out += [[f"{v}**2"] for v in names[:12]]
    out += [[f"({v} - {w})**2"] for n, v in enumerate(names[:8]) for w in names[n + 1 : 8]]
    equal = [i for i, (_, k, _) in enumerate(system.rows) if k == "=="][:12]
    out += [[i, v] for i in equal for v in names[:12]]
    return out


def _combine(system, materials, poly, strict, deadline, best=False):
    """Looks for multipliers. With best, finds the largest t for which poly >= t can be shown."""
    items = [(picked, *_product(system, picked)) for picked in materials]
    columns, atoms = [], {CONST, *poly}
    for n, (_, p, kind) in enumerate(items):
        atoms |= set(p)
        columns.append((n, ONE))
        if kind == "==":
            columns.append((n, -ONE))
    atoms = sorted(atoms)
    place = {m: i for i, m in enumerate(atoms)}
    rows = [{} for _ in atoms]
    for j, (n, sign) in enumerate(columns):
        for m, c in items[n][1].items():
            rows[place[m]][j] = sign * c
    width = len(columns)
    rows[place[CONST]][width] = ONE  # the number left over
    goal = {width: ONE}
    if best:
        rows[place[CONST]][width + 1] = -ONE  # which may be negative here
        size = width + 2
        goal[width + 1] = -ONE
    else:  # leftover + strict multipliers, held to at most 1 so that a best answer exists
        limit = {width: ONE, width + 1: ONE}
        for j, (n, _) in enumerate(columns):
            if items[n][2] == ">":
                goal[j] = ONE
                limit[j] = ONE
        size = width + 2
        if strict:
            rows.append(limit)
        else:
            goal = {}
    right = [poly.get(m, ZERO) for m in atoms] + ([ONE] if strict and not best else [])
    state, x = _simplex(rows, right, goal, size, deadline)
    if state == "none":
        return (None, None) if best else None
    total = {}
    for j, (n, sign) in enumerate(columns):
        if x[j]:
            total[n] = total.get(n, ZERO) + sign * x[j]
    terms = [(t, items[n][0]) for n, t in total.items() if t]
    if best:
        return ("free", None) if state == "unbounded" else (x[width] - x[width + 1], terms)
    return terms


def _search(system, poly, kind, deadline):
    """A proof that the checker accepts, or None."""
    simple = [[i] for i, (_, k, _) in enumerate(system.rows) if k != "!="]
    full = _materials(system, [poly])
    for materials in (simple, full) if len(full) > len(simple) else (simple,):
        terms = _combine(system, materials, poly, False, deadline, best=True)[1]  # the plainest proof, if there is a best one
        if terms is not None and check_proof(system, (poly, kind), terms):
            return terms
        terms = _combine(system, materials, poly, kind == ">", deadline)
        if terms is not None and check_proof(system, (poly, kind), terms):
            return terms
    return None


def _because(system, terms, why=()):
    """The proof in words: the facts used, and how many times each."""
    out = []
    for times, picked in terms:
        texts = [x if isinstance(x, str) else system.facts[system.origin[x]] for x in picked]
        out.append({"times": str(times), "fact": texts[0] if len(texts) == 1 else " multiplied by ".join(f"({t})" for t in texts)})
    rows = {x for _, picked in terms for x in picked if isinstance(x, int)}
    also = set(why).union(*(system.rows[x][2] for x in rows)) - {system.origin[x] for x in rows}
    return out, [system.facts[i] for i in sorted(also)]


def _load(facts):
    if not isinstance(facts, list) or not all(isinstance(f, str) for f in facts):
        raise invalid("facts must be a list of texts, such as ['revenue == 500', 'costs <= 300'].")
    if len(facts) > MAX_FACTS:
        raise invalid(f"At most {MAX_FACTS} facts.")
    return System(facts)


def _world(system, extra, deadline):
    """An example that fits the facts and the extra rows, or None. Only for linear facts."""
    rows = [(p, k) for p, k, _ in system.rows if k != "!="] + extra
    if any(sum(e for _, e in m) > 1 for p, _ in rows for m in p):
        return None
    names = sorted({v for p, _ in rows for m in p for v, _ in m})
    place = {((v, 1),): 2 * i for i, v in enumerate(names)}
    gap = 2 * len(names)  # how far strict comparisons are from failing, at most 1
    width, lines, right = gap + 2, [{gap: ONE, gap + 1: ONE}], [ONE]
    for p, kind in rows:
        line = {}
        for m, c in p.items():
            if m != CONST:
                line[place[m]], line[place[m] + 1] = c, -c
        if kind != "==":
            line[width] = -ONE
            width += 1
            if kind == ">":
                line[gap] = -ONE
        lines.append(line)
        right.append(-p.get(CONST, ZERO))
    state, x = _simplex(lines, right, {gap: ONE}, width, deadline)
    if state == "none" or (any(k == ">" for _, k in rows) and not x[gap]):
        return None
    return _complete(system, {v: x[2 * i] - x[2 * i + 1] for i, v in enumerate(names)})


def _evaluate(node, world):
    if isinstance(node, ast.Constant):
        return node.exact
    if isinstance(node, ast.Name):
        return world[node.id]
    if isinstance(node, ast.UnaryOp):
        x = _evaluate(node.operand, world)
        return -x if isinstance(node.op, ast.USub) else x
    a, b = _evaluate(node.left, world), _evaluate(node.right, world)
    if isinstance(node.op, ast.Pow):
        return a ** int(b)
    return (
        a + b
        if isinstance(node.op, ast.Add)
        else a - b
        if isinstance(node.op, ast.Sub)
        else a * b
        if isinstance(node.op, ast.Mult)
        else a / b
    )


def holds(text, world):
    """Whether a comparison is true for these figures. An example is shown only after this check."""
    tests = {
        "==": lambda x: x == 0,
        ">=": lambda x: x >= 0,
        ">": lambda x: x > 0,
        "<=": lambda x: x <= 0,
        "<": lambda x: x < 0,
        "!=": lambda x: x != 0,
    }
    return all(tests[kind](_evaluate(a, world) - _evaluate(b, world)) for a, kind, b in comparisons(text))


def _fits(system, claim, world, wanted):
    """The example, if it obeys every fact and makes the claim true (or false) as wanted."""
    try:
        if world and all(holds(f, world) for f in system.facts) and holds(claim, world) is wanted:
            return world
    except (KeyError, TypeError, ZeroDivisionError):
        pass
    return None


def _guess(system, claim, wanted, deadline):
    """Tries whole numbers, for claims with products of unknowns."""
    trees = [x for text in [*system.facts, claim] for a, _, b in comparisons(text) for x in (a, b)]
    free = sorted(set().union(*map(_names, trees)) - set(system.known))
    fixed = {}
    for poly, kind, _ in system.rows:  # facts such as x == 5 that were not used as a definition
        if (
            kind == "=="
            and len(poly) <= 2
            and len(only := [m for m in poly if m != CONST]) == 1
            and only[0][0][1] == 1
            and len(only[0]) == 1
        ):
            fixed[only[0][0][0]] = -poly.get(CONST, ZERO) / poly[only[0]]
    rng = random.Random(0)
    for n in range(400):
        if time.monotonic() > deadline:
            break
        world = {v: Fraction(rng.randint(1, 12) if n % 2 else rng.randint(-6, 12), rng.choice((1, 1, 10))) for v in free} | fixed
        if _fits(system, claim, full := _complete(system, world), wanted):
            return full
    return None


def _complete(system, world):
    """Adds the figures that facts define."""
    world = dict(world)
    for name, (n, d) in system.known.items():
        bottom = _value(d, world)
        if not bottom:
            return None
        world[name] = _value(n, world) / bottom
    return world


def _value(p, world):
    total = ZERO
    for m, c in p.items():
        for v, e in m:
            c *= world.get(v, ZERO) ** e
        total += c
    return total


def _plain(x):
    """A fraction as a number people can read."""
    if x is None:
        return None
    if x.denominator == 1:
        return int(x) if abs(x) < 10**15 else str(x)
    d = x.denominator
    while d % 2 == 0:
        d //= 2
    while d % 5 == 0:
        d //= 5
    return float(x) if d == 1 and x.denominator < 10**9 else f"{x} (about {float(x):.6g})" if x.denominator < 10**9 else float(x)


def _conflict(system, deadline):
    terms = _search(system, {}, ">", deadline)
    if terms is None:
        for poly, kind, why in system.rows:  # 5 != 5
            if kind == "!=" and not poly:
                return [system.facts[i] for i in sorted(why)]
        return None
    used = set().union(*(system.rows[x][2] for _, picked in terms for x in picked if isinstance(x, int)))
    return [system.facts[i] for i in sorted(used)]


def prove(facts, claim=None, find=None):
    """Decides whether the facts force the claim, or what they say about a figure."""
    try:
        return _prove(facts, claim, find)
    except Stop as s:
        return dict(s.payload)
    except RecursionError:
        return {"status": "invalid_input", "message": "The formula is nested too deeply."}


def _prove(facts, claim, find):
    if (claim is None) == (find is None):
        raise invalid("Give either a claim to prove or a figure to find.")
    deadline = time.monotonic() + SECONDS
    system = _load(facts)
    clash = _conflict(system, deadline)
    if clash:
        return {
            "status": "ok",
            "verdict": "facts_conflict",
            "conflict": clash,
            "message": "These facts cannot all be true, so they prove nothing.",
        }
    if find is not None:
        return _find(system, find, deadline)

    goals = _claims(system, claim)
    differ = [g for g in goals if g[1] == "!="]
    out = {"status": "ok", "claim": claim}
    if not differ:
        found = [_search(system, p, k, deadline) for p, k, _ in goals]
        if all(t is not None for t in found):
            return out | {"verdict": "proved"} | _explain(system, goals, found)
    against = _refute(system, claim, deadline)
    if against:
        return out | {"verdict": "refuted", "message": "The facts force the opposite."} | against
    if differ and len(goals) == 1:
        poly, _, why = goals[0]
        for sign in (1, -1):
            goal = {m: sign * c for m, c in poly.items()}
            terms = _search(system, goal, ">", deadline)
            if terms is not None:
                return out | {"verdict": "proved"} | _explain(system, [(goal, ">", why)], [terms])
    out |= {"verdict": "not_proved", "message": "The facts do not settle this claim."}
    if system.conditions:
        out["conditions"] = _conditions(system)
    yes = _fits(system, claim, _world(system, [(p, k) for p, k, _ in goals], deadline), True) if not differ else None
    no = None
    for p, k, _ in goals:
        if k != "!=":
            no = no or _fits(system, claim, _world(system, [({m: -c for m, c in p.items()}, ">" if k == ">=" else ">=")], deadline), False)
    no = no or _guess(system, claim, False, deadline)
    yes = yes or _guess(system, claim, True, deadline)
    if no:
        out["claim_is_false_when"] = {k: _plain(v) for k, v in no.items()}
        if yes:
            out["claim_is_true_when"] = {k: _plain(v) for k, v in yes.items()}
    else:
        out["message"] = "No proof was found. That does not show that the claim is false."
    return out


def _conditions(system):
    return [f"{c} is not zero" for c in system.conditions]


def _explain(system, goals, found):
    steps, also = [], set()
    for (_, _, why), terms in zip(goals, found):
        main, more = _because(system, terms, why)
        steps += [m for m in main if m["fact"] not in {s["fact"] for s in steps}]
        also |= set(more)
    out = {
        "proof": steps or "Both sides are the same formula.",
        "checked": "The facts were multiplied and added up again, exactly, by the separate checker.",
    }
    if also:
        out["using"] = sorted(also)
    if system.conditions:
        out["conditions"] = _conditions(system)
    return out


def _refute(system, claim, deadline):
    parts = comparisons(claim)
    for a, kind, b in parts:
        poly, k, why = system.normal(a, kind, b)
        minus = {m: -c for m, c in poly.items()}
        ways = {">=": [(minus, ">")], ">": [(minus, ">=")], "==": [(poly, ">"), (minus, ">")]}.get(k)
        if ways is None:  # != is refuted when both sides are equal
            found = [_search(system, p, ">=", deadline) for p in (poly, minus)]
            if None not in found:
                return _explain(system, [(poly, ">=", why)] * 2, found)
            continue
        for goal in ways:
            terms = _search(system, *goal, deadline)
            if terms is not None:
                return _explain(system, [(*goal, why)], [terms])
    return None


def _find(system, text, deadline):
    """The exact figure if the facts fix it, otherwise the range, and what else would settle it."""
    node = parse(text)
    top, bottom = ratio(node, system.known)
    system.note_divisors(node)
    scale = value_of(bottom)
    if scale is None:
        raise Stop("not_decided", f"{text!r} divides by something the facts do not fix ({show(bottom)}). Find the parts one by one.")
    poly = {m: c / scale for m, c in top.items()}
    materials = _materials(system, [poly])
    low, low_terms = _combine(system, materials, poly, False, deadline, best=True)
    high, high_terms = _combine(system, materials, {m: -c for m, c in poly.items()}, False, deadline, best=True)
    if isinstance(low, Fraction) and not check_proof(system, (p_add(poly, p_const(low), -ONE), ">="), low_terms):
        low = None
    if isinstance(high, Fraction):
        high = -high
        if not check_proof(system, (p_add(p_const(high), poly, -ONE), ">="), high_terms):
            high = None
    low, high = (x if isinstance(x, Fraction) else None for x in (low, high))
    out = {"status": "ok", "find": text}
    if low is not None and low == high:
        why = set().union(*(system.used.get(n, set()) for n in _names(node)))
        return out | {"verdict": "determined", "value": _plain(low)} | _explain(system, [(poly, ">=", why)], [low_terms])
    out |= {"verdict": "range" if low is not None or high is not None else "not_determined", "lowest": _plain(low), "highest": _plain(high)}
    if system.conditions:
        out["conditions"] = _conditions(system)
    names = sorted({v for p in [poly, *(r[0] for r in system.rows)] for m in p for v, _ in m})
    linear = all(sum(e for _, e in m) <= 1 for p in [poly, *(r[0] for r in system.rows)] for m in p)
    if linear and len(names) <= 40:
        enough = [n for n in names if n != text.strip() and _settles(system, n, poly)]
        if enough:
            out["would_settle_it"] = enough
    out["message"] = "The facts do not fix this figure."
    return out


def _settles(system, name, poly):
    """Whether knowing one more figure would fix the answer: is the answer a mix of the equalities and that figure?"""
    rows = [dict(p) for p, k, _ in system.rows if k == "=="] + [{((name, 1),): ONE}]
    target = {m: c for m, c in poly.items() if m != CONST}
    for row in rows:
        row.pop(CONST, None)
    done = []
    for row in rows:
        for lead, r in done:
            if lead in row:
                row = p_add(row, r, -row[lead])
        if row:
            lead = min(row)
            done.append((lead, {m: c / row[lead] for m, c in row.items()}))
    for lead, r in done:
        if lead in target:
            target = p_add(target, r, -target[lead])
    return not target
