# Synthetic population: column-by-column greedy

**French version:** [README.md](README.md)

We reconstruct N individuals described by K categorical attributes. The population must satisfy **exactly** the margin tables and be as diverse as possible. Diversity is measured by the population's **Shannon entropy H(X)** (see [Measuring diversity](#measuring-diversity-shannon-entropy-hx)); the number of distinct personas is tracked as a secondary criterion. Everything is read from a CSV `cell_id,table_id,arity,scope,cell,target`: K, N, the domains, the tables, and their arities.

The method is a **greedy** algorithm: a construction step, followed by a local post-processing step that preserves exact margins. CP-SAT is used only as a reference, to know the optimum.

## At a glance

Instance `constraint_cells.csv`: N = 500 individuals, K = 12 attributes with 3 values each, 45 tables of arity 1 to 4.

| | Mean / best H(X) (nats) | Mean e^H | Distinct (mean / best) | Time per run |
|---|---|---|---|---|
| **entropy objective** (`--dentropy full --dmu 0 --deg4 0.5`) | **5.194 / 5.206** | **180** | 295.0 / 299 | 2.0 s |
| current code default (distinct first) | 5.097 / 5.106 | 164 | 302.4 / 307 | 2.1 s |
| distinct first, H as tie-breaker (`--dentropy full`) | 5.134 / 5.146 | 170 | **313.0 / 318** | 2.0 s |
| proven distinct optimum (CP-SAT) | ≈ 5.1 (estimated) | ≈ 165 | 331 | 900 s |
| theoretical upper bound ln N (500 distinct individuals) | 6.215 | 500 | 500 | |

- All runs are exact: zero error on every cell, rechecked by `Evaluation`.
- e^H is the **effective number of personas**: 180 equally sized personas would have the same entropy as the resulting population, which contains 295.
- Maximizing H and maximizing distinct count pull in different directions: the entropy objective loses 7 distinct personas but reduces large clusters (maximum multiplicity 30 instead of 39, clone pairs −27%).
- The margins alone force at least 169 excess copies; the ln N upper bound is therefore unreachable. The true upper bound (maximum entropy of an exact population) is unknown.

## Quick start (PowerShell, JDK 21)

```powershell
javac -encoding UTF-8 -d out (Get-ChildItem src\*.java).FullName
java -cp out GreedyMain constraint_cells.csv --runs 10                 # writes population.csv (best run)
java -cp out GreedyMain constraint_cells.csv --runs 20 --quiet         # statistics over 20 runs
java -cp out CheckPopulation constraint_cells.csv population.csv       # rechecks a written file
```

For correct accents in the console: `[Console]::OutputEncoding = [Text.Encoding]::UTF8` and
`java -Dstdout.encoding=UTF-8 ...`.

Other commands:

```powershell
java -cp out GreedyMain constraint_cells.csv --runs 20 --quiet --dentropy full --dmu 0 --deg4 0.5   # entropy objective
java -cp out GreedyMain constraint_cells.csv --runs 20 --quiet --declone 0   # construction only
java -cp out GreedyMain constraint_cells.csv --runs 20 --quiet --deg4 0      # without compensated double exchanges
java -cp out Deg4Diag constraint_cells.csv 1 [--cross] population.csv        # improving degree-4 moves
java -cp out Bounds constraint_cells.csv population.csv                      # bounds by propagation
java -cp out Main constraint_cells.csv --runs 2 --time 8000                  # legacy reference

# exact optimum (Python 3.12: pip install ortools pandas); '-' instead of population.csv = no starting solution
python tools\reference_cpsat.py constraint_cells.csv 900 population.csv cpsat_population.csv
# neutral reference (numpy): maximum-entropy distribution P* and a sample of N individuals drawn from P*
python tools\reference_ipf.py constraint_cells.csv
```

## Files

| File | Role |
|---|---|
| `src/GreedyMain.java` | entry point: runs, statistics, writing `population.csv` |
| `src/ColumnGreedy.java` | column-by-column construction (greedy 1, default) |
| `src/ColumnGreedy2.java` | variant: unique slots first, concentrated duplicates (`--greedy 2`) |
| `src/Declone.java` | de-cloning: exchanges that preserve exact margins |
| `src/Evaluation.java` | independent verification (sole judge of results) and metrics |
| `src/CheckPopulation.java` | rechecks a population file |
| `src/Deg4Diag.java`, `Bounds.java`, `Lns.java` | analysis tools (not used by `GreedyMain`) |
| `src/Main.java`, `GreedyBuilder.java`, `LocalSearch.java`, `Population.java` | legacy reference: individual greedy + simulated annealing |
| `tools/reference_cpsat.py` | exact optimum via CP-SAT |
| `tools/reference_ipf.py` | neutral reference: maximum-entropy distribution P* (IPF) |

## Measuring diversity: Shannon entropy H(X)

### Definition

Each persona c is carried by n_c of the N individuals. Draw an individual at random: they have persona c with probability p_c = n_c / N. The population entropy is

**H(X) = − Σ_c p_c ln p_c = ln N − (1/N) Σ_c n_c ln n_c** (in nats).

This is the **uncertainty about the persona of a randomly drawn individual**: the larger it is, the harder it is to guess who will be drawn.

### Interpretation: e^H, the effective number of personas

e^H is the number of personas **all of the same size** that would give the same entropy. It reads as a distinct count corrected for cluster weights.

| Population | H(X) | e^H | Distinct |
|---|---|---|---|
| 500 all-different individuals | ln 500 = 6.215 | 500 | 500 |
| entropy objective | 5.194 | 180 | 295 |
| current code default | 5.097 | 164 | 302 |
| 500 clones | 0 | 1 | 1 |

### Why H instead of distinct count

Distinct count counts each persona as 1, whether it covers 1 or 40 individuals. H weights each persona by its mass: a large cluster makes the population predictable.

Example with 10 individuals:
- **A**: one cluster of 5 plus 5 singletons → 6 distinct, H = 1.50, e^H ≈ 4.5;
- **B**: 5 clusters of 2 → 5 distinct, H = 1.61, e^H = 5.

A has more distinct personas; B is more diverse. Because n ln n is convex, H rewards **balance** in cluster sizes: removing one individual from a cluster of 40 gains a lot, while creating a new persona from a cluster of 2 gains little. Distinct count rewards only the **number** of clusters.

This is why the distinct optimum (CP-SAT, 331) is not the entropy optimum: it concentrates duplicates into two clusters of ×49 and ×46, and its entropy is estimated around 5.1 (e^H ≈ 165), below the 5.19 of the entropy objective with 295 distinct personas.

### What the margins impose

The tables fix exactly the entropy of every projection they cover (H(A3), H(A3, A9), …): it is the same for every exact population. H(X) can increase only by playing on combinations that no table fixes.

Let P̂ be the empirical distribution of an exact population and P* the maximum-entropy distribution under the tables (IPF). Then KL(P̂ ‖ P*) = H(P*) − H(P̂): maximizing H(P̂) moves closer to the least structured distribution compatible with the margins.

### Related measures

- **Σ_b H(X_{−b})**, where X_{−b} is the population with attribute b removed. H(X_{−b}) = ln N if and only if all individuals remain distinct when b is ignored. The deficit D1 = K·ln N − Σ_b H(X_{−b}) is therefore zero if and only if no pair is at distance ≤ 1.
- **Pairs at distance 0, 1, 2**: number of individual pairs that differ on 0 (clones), 1, or 2 attributes.

## Method

Current code default: `--entropy full --dentropy loo --deg4 0.2` (distinct first). Recommended configuration for the entropy objective: `--entropy full --dentropy full --dmu 0 --deg4 0.5`. One run = construction, then 1.5 s of de-cloning.

Vocabulary:
- a **persona** is a combination of values of the K attributes;
- two individuals are **twins** if they are identical on the columns already fixed;
- the **distance** between two individuals is the number of attributes on which they differ (distance 0: clones; distance 1: near-clones).

### 1. Construction (`ColumnGreedy`)

We fix one attribute at a time for the whole population. An exact column is never broken afterward.

1. **Attribute order.** We first take the "perfect" steps: among the attribute's known table projections, one contains all the others, so the column is always feasible. Otherwise, we take the attribute most connected to the columns already fixed.
2. **Fill column a.** Every table containing a imposes exact counts on its projection (known attributes plus a). We process the most constrained individuals first. A value is possible if:
   - it has remaining capacity in all its cells;
   - it satisfies the **integer look-ahead**: for each future attribute c, a group of individuals (same values on attributes connected to c) contains at most cap(g) = Σ_w min_t target_t(g, w) individuals. This is the u_x bound from the course on partial personas.
3. **Choose among possible values.** We separate twins: value v is preferred if it has received few twins of the individual. In `--entropy full` mode (default), the score is 5·10⁴ − δ(n_{g,v}) + α ln(mr), where:
   - n_{g,v} is the number of twins already assigned to v, and δ(n) = (n+1) ln(n+1) − n ln n;
   - mr is the smallest remaining capacity among the cells of v;
   - α = 0.3.

   Each column thus greedily maximizes the conditional entropy H(X_a | X_known). The α ln(mr) term is essential: without it, the choice is myopic and forces clusters in later columns.
4. **When stuck.** We perform a micro-repair of the column, then retry. Next, we backtrack over 1 and then 2 already fixed columns (the attributes of violated tables). Finally, we restart the whole construction, at most 10 times.

### 2. De-cloning (`Declone`)

We start from an exact population and apply moves that **preserve all exact margins**.

**Simple exchange.** Two individuals i and j exchange their values on a set of attributes S. This is allowed only if they coincide on the boundary B(S): the attributes outside S that share a table with S. Every table is then either contained in S ∪ B(S) or disjoint from S, so its counts do not change.

This neighborhood contains **all** two-individual moves. Indeed, if i, j become i′, j′ with the same projections on every table, then on each table i′ takes its values entirely from i or entirely from j. But the table graph is dense: only 85 of the 2047 sets S leave an attribute outside S ∪ B(S). This neighborhood therefore plateaus around 292 distinct personas.

**Compensated double exchange (`--deg4`).** This is a 4-individual move:
- (i, j) exchange S while differing on a boundary attribute f (more generally a set F, 1 ≤ |F| ≤ `--dfmax`). On its own, this move breaks the tables Tf that touch F and S.
- A second pair (k, l) exchanges the same S and exactly cancels the discrepancy. With U = S ∩ ∪Tf and C = ∪Tf \ (S ∪ F), we need:
  - k = (i's values on F, j's on U, i's on C);
  - l = (j's values on F, i's on U, i's on C);
  - k and l equal on B(S) \ F.

For each table in Tf, the cells added by (i, j) are those removed by (k, l), and vice versa. Every other table is in S ∪ (B(S) \ F) or disjoint from S for each pair. These moves exist because the table graph has cycles that no table covers (A3–A9–A11, A0–A2–A4, …). The model is not decomposable: its Markov basis contains moves of degree ≥ 4.

**Search.** We draw an individual i that is a duplicate and a set S:
- simple exchange: we take the best partner j;
- double exchange (probability 0.2): we try up to 4 partners j, then search all pairs (k, l) in one pass over the population.

We keep the best population encountered.

**Score.** Two modes:
- **entropy objective** (`--dentropy full --dmu 0`): the score of a move is N·ΔH(X) = −Δ Σ_c n_c ln n_c;
- **lexicographic** (`--dmu -1`, current default): first the change in distinct count, then, on ties, the entropy criterion chosen by `--dentropy` (H(X) with `full`, Σ_b H(X_{−b}) with `loo`).

Positive and zero gains are accepted. Counts are updated incrementally.

### Measurements (`Evaluation`)

`Evaluation.evaluate` recomputes everything from scratch. It returns:
- the L1 error and the number of distinct personas;
- H(X) and the deficits D1 (radius 1) and D2 (radius 2);
- Σ_b H(X_b | X_{−b});
- pairs of individuals at distance 0, 1, and 2;
- Σ I(X_a ; X_b) over the 19 attribute pairs covered by no table.

## Results

20 runs (seeds 0–19), 1.5 s de-cloning unless stated otherwise, all exact. e^H is rounded to the nearest integer; “—” means not measured.

| Configuration | Mean H(X) | e^H | Mean distinct | Best | Time per run |
|---|---|---|---|---|---|
| construction only (greedy 1, `--entropy off`) | 4.943 | 140 | 251.9 | 266 | 0.7 s |
| construction only (greedy 1, `--entropy full`) | 4.959 | 142 | 256.9 | — | — |
| construction only (greedy 2) | — | — | 258.8 | 270 | 1.1 s |
| + de-cloning by exchanges (`--entropy off --dentropy off --deg4 0`) | 4.993 | 147 | 292.5 | 297 | 2.6 s |
| + entropy (`--entropy full --dentropy loo --deg4 0`) | 5.033 | 153 | 292.8 | 299 | 2.2 s |
| + compensated double exchanges (current code default) | 5.097 | 164 | 302.5 | 307 | 2.2 s |
| current default, 6 s de-cloning (10 runs) | 5.121 | 168 | 307.9 | 311 | 6.6 s |
| distinct first, then H (`--dentropy full`) | 5.134 | 170 | **313.0** | **318** | 2.0 s |
| **entropy objective (`--dentropy full --dmu 0 --deg4 0.5`)** | **5.194** | **180** | 295.0 | 299 | 2.0 s |
| entropy objective, 6 s de-cloning (10 runs) | **5.200** | **181** | 296.6 | — | 6.7 s |
| distinct optimum (CP-SAT, proven) | ≈ 5.1 (estimated) | ≈ 165 | **331** | 331 | 900 s |

The entropy of the CP-SAT population is estimated from its structure (321 singleton personas, clusters of ×49, ×46, and 8 clusters of about 10): the file is no longer available to measure it.

### Comparison with the optimum

| | Distinct | Excess copies | Duplicated personas | Individuals in a duplicate | Max multiplicity |
|---|---|---|---|---|---|
| best run without double exchanges | 302 | 198 | 29 | 227 | 48 |
| best run, default at 6 s | 311 | 189 | 30 | 219 | 37 |
| CP-SAT optimum | **331** | **169** | 10 | 179 | 49 |

- CP-SAT (8 threads, starting from a greedy population at 302) finds 330 in 300 s, then proves the optimum 331 in 900 s. The resulting population is verified exact by `CheckPopulation`.
- The optimum concentrates its duplicates on 10 personas, including two large clusters (×49 and ×46). The other 321 individuals appear once. The greedy spreads its duplicates over about 30 personas: avoidable copies are in the small clusters (×2 to ×7).

### Neutral reference: the maximum-entropy distribution P*

`tools/reference_ipf.py` computes by IPF the maximum-entropy distribution P* under the tables over the 3¹² personas, then the expected measurements for 500 individuals drawn from P*.

**P* is not a realism reference.** IPF produces non-integer weights, and a sample drawn from P* satisfies the margins only on average. Above all, P* assumes independence for everything the tables do not describe, whereas a real population is more structured: if R is a real population satisfying the tables, KL(R ‖ P*) = H(P*) − H(R) ≥ 0, so R has **less** entropy than P*. P* serves only as a neutral comparison point.

Two remarks on similarities between individuals:
- **The margins fix the mean distance.** The proportion of pairs that differ on an attribute depends only on its margin: the mean distance between two individuals is **4.57 out of 12** for every exact population. Four attributes are nearly constant (A8: 98% on one value, A0: 92%, A6: 91%, A10: 90%). Removing nearby pairs necessarily creates more distant ones.
- **Every exact population contains clones**: at least 169 excess copies.

| | H(X) | e^H | Distinct | Pairs d = 0 | d = 1 | **d ≤ 1** | d = 2 | Neighbors at d ≤ 1 per individual |
|---|---|---|---|---|---|---|---|---|
| P* itself | 5.696 | 298 | | | | | | |
| **sample of 500 drawn from P*** | 4.862 ± 0.069 | 129 | 232 | 1935 | 7151 | **9086** | 13420 | 36.3 |
| `--dentropy off --deg4 0` | 4.993 | 147 | 292.7 | 2200 | 7167 | 9367 | — | 37.5 |
| `--dentropy loo --deg4 0` | 5.033 | 153 | 292.8 | 1980 | 7066 | 9046 | 13073 | 36.2 |
| current default (`--deg4 0.2`) | 5.097 | 164 | 302.5 | 1849 | 6866 | 8714 | 13271 | 34.9 |
| `--dentropy loo --dmu 0 --deg4 0` | — | — | 276.9 | 1631 | 6893 | 8524 | 13396 | 34.1 |
| **entropy objective** | **5.194** | **180** | 295.0 | 1344 | 6603 | **7947** | 13789 | 31.8 |

- All our populations have more entropy than a sample from P*: they satisfy the margins exactly and are optimized against clones.
- H(P*) = 5.70 (e^H ≈ 298) is out of reach with 500 whole individuals: the margins force clusters.
- The entropy objective removes 13% of pairs at distance ≤ 1 relative to a sample from P*, mostly clones.

## `GreedyMain` options

Defaults in parentheses.

| Group | Options |
|---|---|
| construction | `--greedy` (1), `--beta` (2.0, twin separation), `--gamma` (1.0, greedy 2 concentration), `--entropy off\|full\|loo` (full), `--alpha` (0.3, weight of ln(mr)), `--lambda` (1.0, weight of H(X_{−b}) in loo mode) |
| feasibility | `--fc on\|off` (on, look-ahead), `--retries` (3), `--backtrack` (40), `--depth` (2), `--restarts` (10), `--repair` (500), `--perfect` (1000), `--cross` (0) |
| de-cloning | `--declone` (1500 ms, 0 = disabled), `--dentropy off\|full\|loo\|near` (loo), `--deg4` (0.2, probability of a double exchange), `--dfmax` (1, maximum \|F\|), `--hguard on\|off` (off, rejects any move that lowers entropy), `--neutral` (1.0, probability of accepting a zero gain) |
| de-cloning, tested variants | `--dmu` (−1 = lexicographic; μ ≥ 0: μ × distinct + N × entropy), `--dradius` (1), `--cycle` (0), `--temp` (0, simulated annealing), `--concentrate on\|off` (off), `--small` (0) |
| de-cloning after each column | `--coldeclone` (0 ms = disabled), `--colfrom` (1), `--colneutral` (1.0), `--colspread on\|off` (off), `--colbound on\|off` (off) |
| runs | `--runs`, `--seed`, `--starts` (1 construction per run), `--out` (population.csv), `--quiet` |

## Experiment log

Each experiment starts with its conclusion. Unless stated otherwise: 20 runs, seeds 0–19, all exact. “Default” means the configuration at that time.

### Construction: history of greedy 1

**Conclusion: 100% exact runs thanks to look-ahead, 2-column backtracking, and restarts.**

| Version | Exact | Time per run | Distinct |
|---|---|---|---|
| initial ColumnGreedy | 2/20 | 0.1–1.8 s | ~240 |
| + targeted backtracking | 62.5% | 0.8 s | 244 |
| + capacity look-ahead | 85.5% | 1.5 s | 244 |
| + "perfect steps" order, 40 backtracks | 293/300 (97.7%) | 0.76 s (max 5.9 s) | 246 |
| + 2-column backtracking, no restart | 200/200 | 0.47 s (max 5.7 s) | 246.5 |
| + restarts | 600/600, 596 on first try | 0.70 s (max 8.4 s) | 246.3 |
| beta = 2 | 40/40 | 1.1 s | 251.1 |
| + 1.5 s de-cloning | 40/40 | 2.3 s (max 7.0 s) | 293.0 (max 302) |

### Construction: greedy 2 (`--greedy 2`)

**Conclusion: better on construction alone (+6.9), worse after de-cloning (−2.3).**

A branch is a partial persona (known attributes, a = v). Its potential is the number of active complete personas that extend it: the branch cannot contain more distinct personas than that.
- Free slot (potential > twins already sent): we separate twins as in greedy 1.
- Full branch: the individual will be a duplicate, so we place it with the most twins (mr × (1 + tw)^gamma).

| gamma | 0.5 | **1** | 2 |
|---|---|---|---|
| Distinct (without de-cloning) | 256.7 | **258.8** | 255.6 |

An earlier version that always preferred high-potential branches produced 243.7: at the start, all branches have a potential of several hundred. An unverified hypothesis for the loss after de-cloning: concentrated duplicates leave fewer useful exchanges.

### Construction: entropy (`--entropy`)

**Conclusion: `full` with α = 0.3 gives +5 reproducible distinct personas; the gain in H(X) is small (+0.01 nat).**

Without de-cloning. `loo` adds to the score λ Σ_b δ(n_{−b,v}), the count of the X_{−b} cell, to penalize near-clones.

| Variant | Distinct | H(X) | e^H | Σ H(X_b \| X_−b) | Pairs d = 1 | Σ I free pairs |
|---|---|---|---|---|---|---|
| off (beta = 2) | 251.9 | 4.943 | 140 | 2.478 | 7131 | 0.372 |
| full, α = 0 | 240.4 | 4.863 | 129 | 2.320 | 7245 | 0.375 |
| full, α = 0.1 | 248.3 | 4.954 | 142 | 2.497 | 6929 | 0.353 |
| **full, α = 0.3** | **256.9** | **4.959** | **142** | 2.505 | 7056 | 0.357 |
| full, α = 0.5 / 1 / 3 | 258.1 / 256.7 / 245.6 | 4.948 / 4.924 / 4.867 | 141 / 138 / 130 | | | |
| loo, α = 0, λ = 1 | 240.1 | 4.865 | 130 | 2.272 | 7167 | 0.355 |
| loo, α = 0.3, λ = 0.03 / 0.1 / 1 | 251.9 / 247.8 / 242.0 | 4.950 / 4.929 / 4.881 | 141 / 138 / 132 | 2.484 / 2.423 / 2.285 | ~7045 | 0.35–0.36 |
| loo, α = 1, λ = 0.1 / 0.3 / 1 / 3 | 257.1 / 253.3 / 244.6 / 242.0 | 4.935 / 4.938 / 4.915 / 4.872 | 139 / 139 / 136 / 131 | | | |

- The greedy gain alone (α = 0) is myopic: it spreads each group without looking at cell margins.
- Control on seeds 100–139: off H = 4.947 ± 0.029; full α = 0.3: 4.950 ± 0.024 (+4.7 distinct).
- After de-cloning: off 292.5 distinct (H = 4.994); full α = 0.3: 294.0 (H = 5.002).
- `loo` lowers Σ H(X_b | X_−b), but mainly because H(X) falls. Σ_b H(X_−b) is better with `full` (57.0) than with `loo` (56.6–56.8).
- Distance-1 pairs (~7000) are dominated by the forced large clusters: a ×48 cluster next to a ×49 one contributes 2352 pairs by itself.

### De-cloning: initial settings

**Conclusion: de-cloning by exchanges plateaus in about 1 s, regardless of the acceptance strategy.**

- **Budget**: beta = 1 gives 284.5 in 1 s and 285.3 in 8 s.
- **Neutral moves**: essential (277 without them, versus 285).
- **Annealing** (6 runs, 4 s): T₀ = 0.3 / 0.6 / 1 / 2 gives 293.0 / 293.5 / 293.7 / 293.0. No gain.
- **Multi-start** (6 runs): 1 × 8 s → 293.2; 4 × 2 s → 295.3; 8 × 1 s → 297.0 (15 s per run).
- **Target the optimum structure** (8 runs): the structure gets closer (20 duplicated personas instead of 35), but the distinct count does not.

| Variant | Mean distinct | Best | Duplicated personas (best) |
|---|---|---|---|
| none | 293.0 | 296 | 35 |
| `--concentrate on` | 293.4 | 297 | 27 |
| `--small 2` | 293.9 | 297 | 23 |
| `--concentrate on --small 2` | 293.8 | 297 | 20 |

### De-cloning after each column (`--coldeclone`)

**Conclusion: +22 distinct personas on construction, but no gain after final de-cloning. Disabled.**

After each exact column, we de-clone the partial population restricted to the known attributes C: S ⊆ C, and i, j coincide on B(S) ∩ C. Every table keeps the counts of its projection on C, so the remainder stays feasible. With `--colbound on`, the objective is Σ_g min(m_g, pot(g)), where pot(g) is the greedy 2 potential.

| Variant | Runs | Mean distinct | Best | Time per run |
|---|---|---|---|---|
| greedy 1 only | 20 | 251.9 | | 0.9 s |
| greedy 1 + `--coldeclone 100` | 20 | **274.5** | | 1.3 s |
| greedy 1 + `--coldeclone 100 --colspread on` | 20 | 274.0 | | 1.5 s |
| greedy 1 + `--coldeclone 100 --colbound on` | 20 | 258.3 | 268 | 1.7 s |
| greedy 2 + `--coldeclone 100` | 20 | **277.1** | 289 | 2.3 s |
| greedy 2 + `--coldeclone 100 --colbound on` | 20 | 264.4 | 277 | 2.1 s |
| **with 1.5 s final de-cloning** | | | | |
| without (seeds 100–139) | 40 | 292.2 | 302 | 2.5 s |
| `--coldeclone 100` (seeds 100–139) | 40 | 292.2 | 300 | 3.2 s |
| `--coldeclone 100 --colbound on` (seeds 100–139) | 40 | 292.5 | 299 | 3.8 s |
| `--coldeclone 30 / 100 / 300` | 20 | 290.1 / 292.8 / 291.9 | | 2.8 / 3.1 / 4.4 s |
| `--coldeclone 100 --colfrom 5 / 8` | 20 | 292.8 / 291.9 | 299 / 297 | 3.0 s |
| `--coldeclone 100 --colneutral 0.3` | 20 | 291.0 | | 3.0 s |
| `--coldeclone 100 --colspread on` | 20 | 293.0 | | 3.1 s |
| greedy 2 + `--coldeclone 100` (± `--colbound on`) | 20 | 288.9 / 292.4 | 294 / 299 | 3.5 s |

Final de-cloning reaches the same plateau (~292) whether construction yields 251 or 275 distinct personas. Avoidable copies do not come from construction, but from the rigidity of the exchange neighborhood.

### De-cloning: entropy criterion (`--dentropy`)

**Conclusion: `--entropy full --dentropy loo` removes 317 pairs at distance ≤ 1 (−3.4%) without losing distinct personas.**

At equal distinct count, the score adds an entropy gain:
- `full` maximizes H(X);
- `loo` maximizes Σ_b H(X_{−b});
- `near` minimizes Σ_b H(X_b | X_{−b}), which counts only distance exactly 1.

| Construction | `--dentropy` | Distinct | H(X) | e^H | Σ H(X_b \| X_−b) | Pairs d = 1 | Σ I free pairs |
|---|---|---|---|---|---|---|
| off | off | 292.5 | 4.993 | 147 | 2.607 | 7179 | 0.392 |
| off | full | 292.4 | 5.024 | 152 | 2.683 | 7156 | 0.380 |
| off | loo | 291.4 | 5.023 | 152 | 2.667 | 7136 | 0.374 |
| off | near | 291.4 | 4.944 | 140 | **2.424** | 6983 | 0.388 |
| **full (α = 0.3)** | **full** | **293.4** | **5.036** | **154** | 2.716 | 7100 | **0.370** |
| loo (α = 0.3, λ = 0.1) | near | 290.5 | 4.941 | 140 | 2.426 | **6903** | 0.383 |

Including clones as well:

| Construction / `--dentropy` | Distinct | Pairs d = 0 | d = 1 | d ≤ 1 |
|---|---|---|---|---|
| off / off | 292.7 | 2200 | 7167 | 9367 |
| off / near | 291.9 | 2408 | 6982 | 9390 |
| off / full | 292.4 | 2050 | 7166 | 9215 |
| off / loo | 291.4 | 2037 | 7121 | 9157 |
| loo (λ = 0.1) / loo | 290.1 | 2005 | 7103 | 9108 |
| **full / loo** | **292.5** | **1975** | **7075** | **9050** |

- At equal distinct count, H(X) and near-clones conflict: raising H spreads duplicates into neighboring personas.
- `near` removes 185 distance-1 pairs but adds 208 clones: it turns near-clones into clones. It is not the right objective.
- Clone pairs come mainly from the two forced large clusters (×46 to ×49, more than 1000 pairs each).

### De-cloning: weighted objective, radius 2, cycles

**Conclusion: only the weighted objective reduces similarities, at the cost of distinct personas. Radius 2 and cycles provide nothing.**

- **Weighted objective** (`--dmu μ`): we maximize μ × distinct + N × Σ_B H(X_{−B}). With small μ, we accept losing distinct personas to remove similarities.
- **Radius 2** (`--dradius 2`): we use Σ_{|B|=2} H(X_{−B}) over the 66 attribute pairs, maximal if and only if no pair is at distance ≤ 2.
- **Cycles** (`--cycle p`): i ← j ← k ← i on S, with the three individuals equal on B(S). A cycle is the composition of two valid exchanges: it does not widen the neighborhood.

| `Declone` (construction `--entropy full`) | Distinct | D1 | Pairs d = 0 | d = 1 | **d ≤ 1** | d = 2 | D2 |
|---|---|---|---|---|---|---|---|
| lexicographic, r = 1 | **292.8** | 16.87 | 1980 | 7066 | 9046 | 13073 | 109.37 |
| `--dmu 30` | 287.1 | 16.76 | 1881 | 6976 | 8856 | 13193 | 108.89 |
| `--dmu 10` | 285.2 | 16.67 | 1796 | 6956 | 8753 | 13293 | 108.51 |
| `--dmu 3` | 280.2 | 16.60 | 1693 | 6932 | 8624 | 13357 | 108.17 |
| `--dmu 0` | 276.9 | **16.57** | **1631** | 6893 | **8524** | 13396 | **108.03** |
| `--dradius 2` | 290.2 | 16.90 | 1971 | 7060 | 9031 | 13066 | 109.50 |
| `--dradius 2 --dmu 0` | 276.1 | 16.60 | 1634 | **6846** | **8480** | 13419 | 108.05 |
| `--cycle 0.3` / `0.6` | 290.5 / 287.2 | 16.87 / 16.89 | | | 9005 / 8961 | | 109.40 / 109.47 |

6 s budget (10 runs): lexicographic 293.5 distinct, d ≤ 1 = 9051; `--dradius 2` 293.0 / 9028; `--cycle 0.3` 292.8 / 9023; `--dmu 0` 276.7 / 8494; `--dmu 0 --dradius 2` 275.8 / 8431.

- From μ = −1 to μ = 0: pairs at distance ≤ 1 −6%, clone pairs −18%, but −16 distinct personas.
- Radius 2: the sum of distances over all pairs is fixed by the margins. Removing pairs at distance ≤ 1 mostly creates distance-2 pairs. The objective remains dominated by d ≤ 1 (a clone pair counts in all 66 projections, a distance-2 pair in only one).

### De-cloning: compensated double exchanges (`--deg4`)

**Conclusion: +10 distinct personas at equal budget, +14 at 6 s, and entropy also increases. Kept as default.**

**Prior diagnostic** (`Deg4Diag`, |F| = 1, on two final populations from `--deg4 0`). The tool scans all persona pairs and all sets S. Each pair's discrepancy is hashed linearly (additive Zobrist hashing), allowing δ₁ + δ₂ = 0 to be tested in O(1). Every move found is rechecked table by table: no false positives.

| Population | Valid exchanges | of which gain distinct | Degree-4 moves | of which gain distinct | of which entropy rises at equal distinct |
|---|---|---|---|---|---|
| seed 0 (293 distinct) | 17,835 | **0** | 309,443 | **137** (max +2) | 1870 |
| seed 1 (296 distinct) | 19,137 | **0** | 371,707 | **211** | 2403 |

The population is a local optimum for exchanges, but not for degree 4.

**Settings:**

| `--deg4` | Distinct | H(X) | e^H | D1 | Pairs d = 0 | d = 1 | **d ≤ 1** | d = 2 | Time per run |
|---|---|---|---|---|---|---|---|---|---|
| 0 | 292.6 | 5.033 | 153 | 16.87 | 1988 | 7080 | 9068 | 13063 | 2.4 s |
| 0.05 | 302.2 | 5.094 | 163 | 16.26 | 1851 | 6876 | 8727 | 13294 | 2.2 s |
| 0.1 | 302.1 | 5.092 | 163 | 16.28 | 1860 | 6849 | 8709 | 13313 | 2.2 s |
| **0.2** | **302.5** | 5.097 | 164 | 16.22 | 1849 | 6866 | 8714 | 13271 | 2.2 s |
| 0.3 | 300.9 | 5.096 | 163 | 16.23 | 1821 | 6848 | 8669 | 13300 | 2.2 s |
| 0.5 | 301.5 | **5.105** | **165** | **16.15** | 1800 | 6787 | 8587 | 13360 | 2.3 s |
| 0.1 / 0.2 with `--dfmax 2` | 301.7 / 302.6 | 5.087 / 5.098 | 162 / 164 | 16.33 / 16.23 | | | 8804 / 8739 | | 2.2 s |
| 0.1 with `--hguard on` | 293.3 | 5.129 | 169 | 15.93 | 1570 | 6745 | 8315 | 13530 | 2.2 s |
| 0 with `--hguard on` | 280.7 | 5.059 | 157 | 16.61 | 1706 | 6934 | 8640 | 13362 | 2.1 s |

6 s budget (10 runs): `--deg4 0` gives 293.5 distinct (best 297, H = 5.036, e^H = 154); **`--deg4 0.2` gives 307.9 (best 311, H = 5.121, e^H = 168)**, d ≤ 1 = 8615.

- The plateau around 292 did come from the neighborhood. With double exchanges, de-cloning still improves between 1.5 s and 6 s.
- The lexicographic score is enough to preserve entropy: H(X) +0.06 nat, D1 16.87 → 16.22.
- Any probability between 0.05 and 0.2 gives the same result. |F| = 2 adds nothing.
- `--hguard on` (no move that lowers Σ H(X_{−b})) costs a lot in distinct personas: paths that gain them often pass through a small entropy drop.

**Double exchanges on two different sets S** (`Deg4Diag --cross`, on a final population from the 302-distinct default, 6 s): the second pair may exchange a different set S′. Out of 689,167 exact moves, only 35,066 use S′ ≠ S, and **2** of them gain a distinct persona (versus 101 with the same S). Same result with |F| ≤ 2. Ruled out.

Since this version, `Deg4Diag` enumerates each pair move only once (A = S ∩ d is enough to describe it), instead of revisiting it for each of the 2047 sets S. The diagnostic drops from 53 s to 6 s, but its counters now refer to distinct moves: they are not comparable to the table above.

### Entropy objective (`--dentropy full --dmu 0`)

**Conclusion: maximizing H(X) directly gives 5.194 nats (e^H = 180), i.e. +0.10 nat over the current default, at the cost of 7 distinct personas. Double exchanges are essential for it.**

With `--dmu 0`, de-cloning no longer has a distinct-count term: the score of a move is N·ΔH(X).

| Configuration | Mean H(X) | Best H | Mean e^H | Distinct | Max mult. (best run) | Pairs d = 0 | d = 1 | d = 2 | Time per run |
|---|---|---|---|---|---|---|---|---|---|
| current default (`--dentropy loo`, lexicographic) | 5.097 | 5.106 | 164 | 302.4 | 39 | 1838 | 6845 | 13267 | 2.1 s |
| `--dentropy full` (lexicographic) | 5.134 | 5.146 | 170 | **313.0** | 40 | 1840 | 6828 | 13296 | 2.0 s |
| `--dentropy full --dmu 0` (`--deg4 0.2`) | 5.177 | 5.204 | 177 | 292.0 | 30 | 1365 | 6633 | 13743 | 2.9 s |
| `--dentropy full --dmu 0 --deg4 0` | 5.068 | 5.091 | 159 | 278.1 | 40 | 1636 | 6937 | 13380 | 2.9 s |
| **`--dentropy full --dmu 0 --deg4 0.5`** | **5.194** | **5.206** | **180** | 295.0 | 30 | **1344** | **6603** | 13789 | 2.0 s |
| `--dentropy full --dmu 0 --deg4 0.8` / `1` | 5.173 / 5.174 | | 176 / 177 | 292.1 / 292.3 | | | | | 3.7 / 3.4 s |
| `--deg4 0.5 --neutral 0.3` (10 runs) | 5.178 | | 177 | 292.3 | | | | | 2.0 s |
| `--deg4 0.5`, 6 s de-cloning (10 runs) | 5.200 | | 181 | 296.6 | | 1344 | 6586 | 13757 | 6.7 s |

- Maximizing H means balancing clusters rather than creating personas: −7 distinct, but max multiplicity drops from 39 to 30 and clone pairs fall by 27%.
- Without double exchanges, entropy falls back to 5.068: the simple-exchange neighborhood is too rigid.
- The search plateaus quickly: 6 s instead of 1.5 s adds only +0.006 nat.
- Lexicographic mode with `--dentropy full` improves the current default **on both criteria** (313 distinct instead of 302, H 5.134 instead of 5.097).
- Some `--dmu 0` runs last up to 20 s even though de-cloning is limited to 1.5 s. The cause has not yet been investigated.

### Optimum analyses

**Conclusion: local arguments bound nothing, and small groups are rigid.**

- **`Bounds`** propagates lo_x ≤ n_x ≤ hi_x cell by cell over the 11,453 active personas. It concludes nothing (lo = 0 everywhere, bound = 500): each cell contains too many possible personas.
- **`Lns`** rebuilds with `ColumnGreedy` a subgroup of m individuals close to a duplicate, using its own counts. No improvement in 8 s from 302. For m = 30, 79% of reconstructions return exactly the same group (m = 60: 34/58; m = 120: 109/352). With arity-3 and arity-4 tables, a small group's counts determine it almost entirely.

## Remaining directions (within a greedy approach)

- Target H(X) during construction, not only during de-cloning.
- Ejection chains: a discrepancy compensated across several pairs (degree 6 and above).
- Exact enumeration of moves on 3 or 4 individuals.
- Combine greedy 2 (best raw population) with de-cloning adapted to concentrated duplicates.
- Choose attribute order based on final diversity, not only feasibility.

Already tested without gain: de-cloning after each column, three-individual cycles, annealing, radius 2, double exchanges on two different sets S.

## Automated GitHub Issue Acceptance and PR Gate Pipelines

This repository uses the `ai-check-issue` `v0.4.0` SHA-pinned reusable Issue review workflow in [.github/workflows/issue-acceptance.yml](.github/workflows/issue-acceptance.yml) (with trusted test allowlist [.github/issue-acceptance/test-registry.json](.github/issue-acceptance/test-registry.json)) alongside a fail-closed PR duplicate-functionality merge gate in [.github/workflows/pr-duplicate-gate.yml](.github/workflows/pr-duplicate-gate.yml) and [tools/pr_duplicate_gate/cli.py](tools/pr_duplicate_gate/cli.py).

- **Documentation:** See [docs/issue-acceptance.md](docs/issue-acceptance.md) for the updated architecture diagram, Open Milestones triage policy (`auto_close_not_planned: false`), PR duplicate-functionality merge gate (`90d` / `100` merged PR window, Fork PR `maintainer_dispatch` isolation), randomized-nonce prompt-injection isolation, dual-digest (`criteria_digest` + `test_plan_digest`) maintainer approval syntax, daily `$1.00` budget ledger controls, and explicit trade-offs.
- **Activation secret:** Configure `DEEPSEEK_API_KEY` in GitHub Repository Settings -> Secrets and variables -> Actions (default `deepseek` / `deepseek-flash`, Thinking Mode enabled with `max_output_tokens: 8192`, policy config in [.github/issue-acceptance/config.json](.github/issue-acceptance/config.json)).
- **Local offline verification:** Run `python -m unittest discover -s tests -v` (set `NO_PROXY=127.0.0.1,localhost` if a local HTTP proxy intercepts loopback connections).
