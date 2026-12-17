#!/usr/bin/env python3
"""Futoshiki solver: bitmask domains, queue propagation, MRV branching.

Propagation rules, iterated to a fixed point:
  * a singleton cell removes its value from row/column peers;
  * an inequality a < b keeps only values < max(b) in a and > min(a) in b;
  * a value that fits in exactly one cell of a row/column (hidden single)
    is assigned to that cell, and a naked pair (two cells of a unit sharing
    the same two values) removes those values from the rest of the unit;
    only rows/columns touched since the last scan are re-examined.
Branching picks the smallest domain (MRV), ties toward the most
inequality-constrained cell, and tries the least-constraining value first.

Reads one batch file from /input/<id>.in and writes /output/<id>.out.
Falls back to stdin -> stdout when /input has no .in file (local checks).
"""
import os
import sys

sys.setrecursionlimit(10000)

POP = [bin(i).count("1") for i in range(256)]
# Impact weight of a peer domain by its size, for value ordering.
IMPACT = [0, 0, 12, 8, 6, 5, 4, 3, 3]
# LT_MASK[m]: values < m.  GT_MASK[m]: values > m.  (value v is bit v-1)
LT_MASK = [(1 << (m - 1)) - 1 if m >= 1 else 0 for m in range(10)]
GT_MASK = [0xFF ^ ((1 << m) - 1) for m in range(10)]

# Per-N cached structures: peers, row units, column units, dirty bits.
_CACHE = {}


def structures(n):
    got = _CACHE.get(n)
    if got is not None:
        return got
    peers = []
    for r in range(n):
        for c in range(n):
            ps = [r * n + cc for cc in range(n) if cc != c]
            ps += [rr * n + c for rr in range(n) if rr != r]
            peers.append(tuple(ps))
    rows = tuple(tuple(r * n + c for c in range(n)) for r in range(n))
    cols = tuple(tuple(r * n + c for r in range(n)) for c in range(n))
    row_of = tuple(i // n for i in range(n * n))
    col_of = tuple(i % n for i in range(n * n))
    dirty_bit = tuple((1 << r) | (1 << (c + 8)) for r, c in zip(row_of, col_of))
    full = (1 << n) - 1
    gt = tuple(g & full for g in GT_MASK)
    got = (tuple(peers), rows, cols, dirty_bit, full, gt)
    _CACHE[n] = got
    return got


def propagate(dom, stack, ctx):
    """Propagate from the cells in `stack` (domains already changed).

    ctx = (peers, rows, cols, dirty_bit, full, gt, gt, adj_less, adj_greater)
    where adj_less[x] holds cells y with x < y and adj_greater[x] cells y
    with x > y.  Returns False on contradiction.
    """
    peers, rows, cols, dirty_bit, full, gt, adj_less, adj_greater = ctx
    dirty = 0
    for x in stack:
        dirty |= dirty_bit[x]
    while True:
        while stack:
            x = stack.pop()
            d = dom[x]
            if d == 0:
                return False
            if d & (d - 1) == 0:
                for p in peers[x]:
                    pd = dom[p]
                    if pd & d:
                        nd = pd ^ d
                        if nd == 0:
                            return False
                        dom[p] = nd
                        dirty |= dirty_bit[p]
                        stack.append(p)
            less = adj_less[x]
            if less:
                mask = gt[(d & -d).bit_length()]
                for y in less:
                    yd = dom[y]
                    nd = yd & mask
                    if nd != yd:
                        if nd == 0:
                            return False
                        dom[y] = nd
                        dirty |= dirty_bit[y]
                        stack.append(y)
            greater = adj_greater[x]
            if greater:
                mask = LT_MASK[d.bit_length()]
                for y in greater:
                    yd = dom[y]
                    nd = yd & mask
                    if nd != yd:
                        if nd == 0:
                            return False
                        dom[y] = nd
                        dirty |= dirty_bit[y]
                        stack.append(y)
        # Hidden singles in touched rows/columns only.
        assigned = False
        pending = dirty
        dirty = 0
        for units, mask in ((rows, pending & 0xFF), (cols, (pending >> 8) & 0xFF)):
            while mask:
                bit = mask & -mask
                mask ^= bit
                unit = units[bit.bit_length() - 1]
                once = 0
                twice = 0
                pair_seen = None
                pair_found = None
                for c in unit:
                    d = dom[c]
                    twice |= once & d
                    once |= d
                    if POP[d] == 2:
                        if pair_seen is None:
                            pair_seen = [d]
                        elif d in pair_seen:
                            if pair_found is None:
                                pair_found = [d]
                            elif d not in pair_found:
                                pair_found.append(d)
                        else:
                            pair_seen.append(d)
                if once != full:
                    return False
                for pair in pair_found or ():
                    for c in unit:
                        d = dom[c]
                        if d != pair and d & pair:
                            nd = d & ~pair
                            if nd == 0:
                                return False
                            dom[c] = nd
                            dirty |= dirty_bit[c]
                            stack.append(c)
                            assigned = True
                hidden = once & ~twice
                while hidden:
                    hbit = hidden & -hidden
                    hidden ^= hbit
                    for c in unit:
                        if dom[c] & hbit:
                            if dom[c] != hbit:
                                dom[c] = hbit
                                dirty |= dirty_bit[c]
                                stack.append(c)
                                assigned = True
                            break
                    else:
                        return False
        if not assigned:
            return True
        # `dirty` already holds the units of every cell changed above;
        # the queue loop adds the units of cells it changes next.


def search(dom, ctx, degree, results, limit):
    """Depth-first search; appends up to `limit` solutions (domain lists)."""
    best = -1
    best_size = 100
    best_deg = -1
    for i, d in enumerate(dom):
        size = POP[d]
        if size > 1 and (size < best_size or
                         (size == best_size and degree[i] > best_deg)):
            best = i
            best_size = size
            best_deg = degree[i]
    if best < 0:
        results.append(dom)
        return
    # Least-constraining value first: score each candidate by the total
    # impact on peer domains (small peer domains weigh more).  The correct
    # value tends to disturb peers least, so wrong branches are rarer.
    d = dom[best]
    bits = []
    while d:
        bit = d & -d
        d ^= bit
        bits.append(bit)
    if len(bits) == 2:
        b0, b1 = bits
        s0 = s1 = 0
        for p in ctx[0][best]:
            pd = dom[p]
            if pd & b0:
                s0 += IMPACT[POP[pd]]
            if pd & b1:
                s1 += IMPACT[POP[pd]]
        if s1 < s0:
            bits = [b1, b0]
    elif len(bits) > 2:
        scored = []
        for bit in bits:
            score = 0
            for p in ctx[0][best]:
                pd = dom[p]
                if pd & bit:
                    score += IMPACT[POP[pd]]
            scored.append((score, bit))
        scored.sort()
        bits = [bit for _, bit in scored]
    for bit in bits:
        child = dom[:]
        child[best] = bit
        if propagate(child, [best], ctx):
            search(child, ctx, degree, results, limit)
            if len(results) >= limit:
                return


def solve_puzzle(n, givens, ineq, limit=1):
    """givens: flat list of N*N ints (0 = empty).
    ineq: list of (smaller_cell, larger_cell) flat indices.
    Returns list of solutions, each a flat list of values 1..N."""
    peers, rows, cols, dirty_bit, full, gt = structures(n)
    adj_less = [[] for _ in range(n * n)]
    adj_greater = [[] for _ in range(n * n)]
    degree = [0] * (n * n)
    stack = []
    seen = bytearray(n * n)
    for a, b in ineq:
        adj_less[a].append(b)
        adj_greater[b].append(a)
        degree[a] += 1
        degree[b] += 1
        if not seen[a]:
            seen[a] = 1
            stack.append(a)
        if not seen[b]:
            seen[b] = 1
            stack.append(b)
    ctx = (peers, rows, cols, dirty_bit, full, gt,
           tuple(tuple(a) for a in adj_less),
           tuple(tuple(a) for a in adj_greater))
    dom = [full if g == 0 else 1 << (g - 1) for g in givens]
    for i, g in enumerate(givens):
        if g and not seen[i]:
            stack.append(i)
    if not propagate(dom, stack, ctx):
        return []
    results = []
    search(dom, ctx, degree, results, limit)
    return [[d.bit_length() for d in sol] for sol in results]


def solve_batch(data):
    """data: bytes of the whole input file. Returns output text."""
    nums = list(map(int, data.split()))
    if not nums:
        return ""
    pos = 1
    t = nums[0]
    out_lines = []
    for _ in range(t):
        n = nums[pos]
        k = nums[pos + 1]
        pos += 2
        givens = nums[pos:pos + n * n]
        pos += n * n
        ineq = []
        for _ in range(k):
            r1, c1, r2, c2 = nums[pos:pos + 4]
            pos += 4
            ineq.append((r1 * n + c1, r2 * n + c2))
        sol = solve_puzzle(n, givens, ineq, 1)[0]
        for r in range(n):
            out_lines.append(" ".join(map(str, sol[r * n:(r + 1) * n])))
    return "\n".join(out_lines) + "\n"


def main():
    in_dir = os.environ.get("FUTOSHIKI_INPUT_DIR", "/input")
    out_dir = os.environ.get("FUTOSHIKI_OUTPUT_DIR", "/output")
    name = None
    try:
        for entry in sorted(os.listdir(in_dir)):
            if entry.endswith(".in"):
                name = entry
                break
    except OSError:
        name = None
    if name is not None:
        with open(os.path.join(in_dir, name), "rb") as fh:
            data = fh.read()
        text = solve_batch(data)
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name[:-3] + ".out"), "w") as fh:
            fh.write(text)
    else:
        sys.stdout.write(solve_batch(sys.stdin.buffer.read()))


if __name__ == "__main__":
    main()
