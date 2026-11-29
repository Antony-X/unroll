"""Taste fingerprint experiment on the SUSHI preference data (Kamishima 2003), CPU only.

Question: if we know WHO tapped, how much better can we predict that person's next choices than one model of everyone
(Bradley-Terry, "one population")? And how many taps does a person's fingerprint need?

Data: sushi3b.5000.10.order. 5000 Japanese respondents, each ranked 10 of 100 sushi (the 10 differ per person).
A ranking of 10 gives 45 "which is better?" pairs. The data licence allows research use but forbids redistribution,
so supply the original files from the author with --data.

Users are split 3000 train / 1000 val / 1000 test (seeded). Every model is fitted on train users only; d and the
regularisation strengths are picked on val users; numbers are reported on test users, who are never seen in training.

Cold-start protocol for each val/test user (seeded, fixed per user):
  NEW-ITEMS:  6 of their 10 sushi are "context", the other 4 are "eval". Up to 15 context pairs (among context sushi)
              are revealed as taps; we predict the 6 eval pairs, which share no sushi with the taps. Any gain here
              must come from taste transferring to new items, not from transitivity of the same items.
  SAME-ITEMS: 15 of the 45 pairs are eval; up to 30 of the other pairs are revealed as taps.
Models (score s(u, i); P(i beats j) = sigmoid(s_i - s_j)):
  pop       one Bradley-Terry score per sushi, fitted on all train taps (the "average everyone" baseline)
  group     pop + additive offsets per gender, age band and current region (a "target audience" model; uses no taps)
  offsets   pop + a free per-user offset per sushi, MAP from the user's own taps (no sharing across people)
  features  pop + z_u . phi_i, phi = 18 shipped sushi features (oiliness, price, fish group...); z_u MAP from taps
  fprint    b_i + z_u . v_i  (low-rank). b, V learned on train users; a new user's z (the fingerprint, d numbers)
            is the MAP estimate from their k taps under a Gaussian prior fitted to the train users' z.
Also measured: descriptive pairwise majority agreement on the survey.

"""
import argparse, itertools, json
from pathlib import Path

import numpy as np
import torch

torch.set_num_threads(8)
N_ITEMS = 100
KS_NEW = [0, 1, 2, 3, 5, 10, 15]
KS_SAME = [0, 1, 2, 3, 5, 10, 20, 30]


# ---------------------------------------------------------------- data
def load(data_dir):
    lines = (data_dir / "sushi3b.5000.10.order").read_text().split("\n")[1:]
    orders = np.array([[int(x) for x in l.split()[2:]] for l in lines if l.strip()])
    udata = np.loadtxt(data_dir / "sushi3.udata", dtype=int)
    assert orders.shape == (5000, 10) and udata.shape[0] == 5000
    demo = {"gender": udata[:, 1], "age": udata[:, 2], "region": udata[:, 8], "eastwest": udata[:, 9]}
    idata = [l.split("\t") for l in (data_dir / "sushi3.idata").read_text(encoding="euc_jp").splitlines() if l.strip()]
    cat = np.array([[int(r[2]), int(r[3])] for r in idata], dtype=float)
    minor = np.eye(12)[[int(r[4]) for r in idata]]
    num = np.array([[float(x) for x in r[5:9]] for r in idata])
    num = (num - num.mean(0)) / num.std(0)
    feats = np.concatenate([cat - cat.mean(0), minor - minor.mean(0), num], 1).astype(np.float32)
    assert feats.shape == (N_ITEMS, 18)
    return orders, demo, torch.as_tensor(feats)


def ranked_pairs(order, idx_pairs=None):
    """(winner, loser) item pairs from a ranking (top item = most preferred)."""
    idx_pairs = idx_pairs if idx_pairs is not None else list(itertools.combinations(range(len(order)), 2))
    return [(order[a], order[b]) for a, b in idx_pairs]


def to_arrays(rows, rng):
    """rows: list of (user, winner, loser) -> (u, i, j, y) with a random side, y = 1 if i won."""
    rows = np.asarray(rows, dtype=np.int64).reshape(-1, 3)
    flip = rng.random(len(rows)) < 0.5
    i = np.where(flip, rows[:, 2], rows[:, 1])
    j = np.where(flip, rows[:, 1], rows[:, 2])
    return rows[:, 0], i, j, (~flip).astype(np.float32)


def make_protocol(orders, users, rng):
    """Per user: context pairs (a revealed order) and eval pairs, for both protocols."""
    out = {}
    for u in users:
        o = orders[u]
        perm = rng.permutation(10)
        ctx_items, ev_items = o[np.sort(perm[:6])], o[np.sort(perm[6:])]   # sorted positions keep rank order
        new_ctx = ranked_pairs(ctx_items)
        new_ctx = [new_ctx[t] for t in rng.permutation(len(new_ctx))]
        new_ev = ranked_pairs(ev_items)
        allp = ranked_pairs(o)
        p = rng.permutation(45)
        same_ev = [allp[t] for t in p[:15]]
        same_ctx = [allp[t] for t in p[15:]]
        out[u] = {"new": (new_ctx, new_ev), "same": (same_ctx, same_ev)}
    return out


# ---------------------------------------------------------------- models
def bce(logit, y, w=None):
    l = torch.nn.functional.binary_cross_entropy_with_logits(logit, y, reduction="none")
    return (l * w).sum() if w is not None else l.sum()


def fit_pop(i, j, y, lam=1.0, w=None, steps=300):
    i, j, y = map(torch.as_tensor, (i, j, y))
    w = None if w is None else torch.as_tensor(w, dtype=torch.float32)
    b = torch.zeros(N_ITEMS, requires_grad=True)
    opt = torch.optim.LBFGS([b], max_iter=steps, line_search_fn="strong_wolfe")

    def closure():
        opt.zero_grad()
        loss = bce(b[i] - b[j], y, w) + lam * (b ** 2).sum()
        loss.backward()
        return loss
    opt.step(closure)
    return b.detach()


def fit_group(i, j, y, gfeat, lam_b, lam_g):
    """b_i + sum_f o_f[value, i]. gfeat: dict name -> per-row category ints."""
    i, j, y = map(torch.as_tensor, (i, j, y))
    b = torch.zeros(N_ITEMS, requires_grad=True)
    offs = {f: torch.zeros(int(v.max()) + 1, N_ITEMS, requires_grad=True) for f, v in gfeat.items()}
    gv = {f: torch.as_tensor(v) for f, v in gfeat.items()}
    params = [b] + list(offs.values())
    opt = torch.optim.LBFGS(params, max_iter=400, line_search_fn="strong_wolfe")

    def closure():
        opt.zero_grad()
        s = b[i] - b[j]
        for f, o in offs.items():
            s = s + o[gv[f], i] - o[gv[f], j]
        loss = bce(s, y) + lam_b * (b ** 2).sum() + lam_g * sum((o ** 2).sum() for o in offs.values())
        loss.backward()
        return loss
    opt.step(closure)
    return b.detach(), {f: o.detach() for f, o in offs.items()}


def fit_lowrank(u, i, j, y, n_users, d, lam, steps=600, seed=0):
    g = torch.Generator().manual_seed(seed)
    u, i, j, y = map(torch.as_tensor, (u, i, j, y))
    b = torch.zeros(N_ITEMS, requires_grad=True)
    V = (0.1 * torch.randn(N_ITEMS, d, generator=g)).requires_grad_()
    Z = (0.1 * torch.randn(n_users, d, generator=g)).requires_grad_()
    opt = torch.optim.Adam([b, V, Z], lr=0.05)
    for _ in range(steps):
        opt.zero_grad()
        s = b[i] - b[j] + (Z[u] * (V[i] - V[j])).sum(1)
        loss = bce(s, y) + lam * ((Z ** 2).sum() + (V ** 2).sum()) + 1e-2 * (b ** 2).sum()
        loss.backward()
        opt.step()
    return b.detach(), V.detach(), Z.detach()


def infer_z(ctx_rows, n, b, V, prior_prec, steps=100):
    """MAP fingerprint for n new users from (user_slot, i, j, y) taps; prior N(0, prior_prec^-1)."""
    d = V.shape[1]
    z = torch.zeros(n, d, requires_grad=True)
    if len(ctx_rows[0]) == 0:
        return z.detach()
    us, i, j, y = map(torch.as_tensor, ctx_rows)
    opt = torch.optim.LBFGS([z], max_iter=steps, line_search_fn="strong_wolfe")

    def closure():
        opt.zero_grad()
        s = b[i] - b[j] + (z[us] * (V[i] - V[j])).sum(1)
        loss = bce(s, y) + 0.5 * torch.einsum("nd,de,ne->", z, prior_prec, z)
        loss.backward()
        return loss
    opt.step(closure)
    return z.detach()


def infer_offsets(ctx_rows, n, b, tau2, steps=100):
    w = torch.zeros(n, N_ITEMS, requires_grad=True)
    if len(ctx_rows[0]) == 0:
        return w.detach()
    us, i, j, y = map(torch.as_tensor, ctx_rows)
    opt = torch.optim.LBFGS([w], max_iter=steps, line_search_fn="strong_wolfe")

    def closure():
        opt.zero_grad()
        s = b[i] - b[j] + w[us, i] - w[us, j]
        loss = bce(s, y) + 0.5 / tau2 * (w ** 2).sum()
        loss.backward()
        return loss
    opt.step(closure)
    return w.detach()


# ---------------------------------------------------------------- evaluation helpers
def rows_for(users, proto, which, k, part):
    """Stack context (part=0, first k) or eval (part=1) pairs of each user; user index = slot in `users`."""
    us, i, j = [], [], []
    for slot, u in enumerate(users):
        pairs = proto[u][which][part]
        pairs = pairs[:k] if part == 0 else pairs
        for a, c in pairs:
            us.append(slot); i.append(a); j.append(c)
    us, i, j = (np.asarray(x, dtype=np.int64) for x in (us, i, j))
    return us, i, j, np.ones(len(us), dtype=np.float32)   # winner always first: y = 1


def per_user_acc(us, correct, n):
    tot = np.bincount(us, minlength=n)
    hit = np.bincount(us, weights=correct.astype(float), minlength=n)
    return hit / np.maximum(tot, 1)


def boot_ci(x, rng, B=2000):
    m = [rng.choice(x, len(x)).mean() for _ in range(B)]
    return float(np.mean(x)), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def score_users(users, proto, which, k, model, P):
    """Per-user accuracy on eval pairs. Ties (score difference exactly 0) count 0.5."""
    n = len(users)
    ev = rows_for(users, proto, which, k, 1)
    us, i, j = (torch.as_tensor(x) for x in ev[:3])
    if model == "pop":
        s = P["pop"][i] - P["pop"][j]
    elif model == "group":
        b, offs, demo_users = P["group"]
        s = b[i] - b[j]
        for f, o in offs.items():
            g = torch.as_tensor(demo_users[f])[us]
            s = s + o[g, i] - o[g, j]
    elif model == "fprint":
        b, V, prec = P["fprint"]
        z = infer_z(rows_for(users, proto, which, k, 0), n, b, V, prec)
        s = b[i] - b[j] + (z[us] * (V[i] - V[j])).sum(1)
    elif model == "fprint_leaky":   # DIAGNOSTIC ONLY: z fitted on the eval pairs themselves (upper bound)
        b, V, prec = P["fprint"]
        z = infer_z(ev, n, b, V, prec)
        s = b[i] - b[j] + (z[us] * (V[i] - V[j])).sum(1)
    elif model == "features":       # fingerprint = a weight per sushi feature (oiliness, price, fish group...)
        b, F, prec = P["features"]
        z = infer_z(rows_for(users, proto, which, k, 0), n, b, F, prec)
        s = b[i] - b[j] + (z[us] * (F[i] - F[j])).sum(1)
    elif model == "offsets":
        b, tau2 = P["offsets"]
        w = infer_offsets(rows_for(users, proto, which, k, 0), n, b, tau2)
        s = b[i] - b[j] + w[us, i] - w[us, j]
    correct = (s > 0).float() + 0.5 * (s == 0).float()
    return per_user_acc(ev[0], correct.numpy(), n)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    torch.manual_seed(a.seed)
    orders, demo, feats = load(a.data)
    perm = rng.permutation(5000)
    tr, va, te = perm[:3000], perm[3000:4000], perm[4000:]
    res = {"seed": a.seed, "n_train": 3000, "n_val": 1000, "n_test": 1000}

    # train taps: all 45 pairs of every train user
    tr_rows = [(slot, w, l) for slot, u in enumerate(tr) for w, l in ranked_pairs(orders[u])]
    tu, ti, tj, ty = to_arrays(tr_rows, rng)
    proto = make_protocol(orders, np.concatenate([va, te]), rng)

    # 1. ceiling of ANY single ranking: majority agreement per sushi pair, over all 5000 people
    cnt = np.zeros((N_ITEMS, N_ITEMS))
    for o in orders:
        for w, l in ranked_pairs(o):
            cnt[w, l] += 1
    tot = cnt + cnt.T
    iu = np.triu_indices(N_ITEMS, 1)
    m = tot[iu] >= 30
    maj = np.maximum(cnt[iu], cnt.T[iu])[m] / tot[iu][m]
    res["majority_ceiling"] = {"pairs_with_30plus_raters": int(m.sum()),
                               "weighted_majority_agreement": float((maj * tot[iu][m]).sum() / tot[iu][m].sum()),
                               "share_of_pairs_majority_below_60pct": float((maj < 0.6).mean())}

    # 2. fit models on train users; tune on val users
    P = {"pop": fit_pop(ti, tj, ty, lam=1.0)}
    demo_va = {f: v[va] for f, v in demo.items()}
    demo_te = {f: v[te] for f, v in demo.items()}
    gcols = ("gender", "age", "region")
    tune = {}
    best = None
    for lam_g in (1.0, 10.0, 100.0):
        b, offs = fit_group(ti, tj, ty, {f: demo[f][tr][tu] for f in gcols}, 1.0, lam_g)
        P["group"] = (b, offs, demo_va)
        acc = float(np.mean([score_users(va, proto, w, 0, "group", P).mean() for w in ("new", "same")]))
        tune[f"group lam_g={lam_g}"] = acc
        if best is None or acc > best[0]:
            best = (acc, b, offs, lam_g)
    group_params = best[1:3]; res["group_lam"] = best[3]

    best = None
    for d in (2, 4, 8):
        for lam in (1.0, 3.0, 10.0, 30.0):
            b, V, Z = fit_lowrank(tu, ti, tj, ty, 3000, d, lam, seed=a.seed)
            prec = torch.linalg.inv(torch.cov(Z.T).reshape(d, d) + 1e-3 * torch.eye(d))
            P["fprint"] = (b, V, prec)
            acc = float(np.mean([score_users(va, proto, "new", k, "fprint", P).mean() for k in (3, 15)]))
            tune[f"fprint d={d} lam={lam}"] = acc
            if best is None or acc > best[0]:
                best = (acc, (b, V, prec), d, lam)
    fp_params = best[1]; res["fprint_d"], res["fprint_lam"] = best[2], best[3]

    best = None
    for s2 in (0.01, 0.03, 0.1, 0.3, 1.0):
        P["features"] = (P["pop"], feats, torch.eye(18) / s2)
        acc = float(np.mean([score_users(va, proto, "new", k, "features", P).mean() for k in (3, 15)]))
        tune[f"features s2={s2}"] = acc
        if best is None or acc > best[0]:
            best = (acc, s2)
    res["features_s2"] = best[1]
    P["features"] = (P["pop"], feats, torch.eye(18) / best[1])

    best = None
    for tau2 in (0.3, 1.0, 3.0, 10.0):
        P["offsets"] = (P["pop"], tau2)
        acc = float(np.mean([score_users(va, proto, "same", k, "offsets", P).mean() for k in (3, 30)]))
        tune[f"offsets tau2={tau2}"] = acc
        if best is None or acc > best[0]:
            best = (acc, tau2)
    res["offsets_tau2"] = best[1]
    res["val_tuning"] = tune

    # 3. test users
    P["group"] = (*group_params, demo_te)
    P["fprint"] = fp_params
    P["offsets"] = (P["pop"], res["offsets_tau2"])
    brng = np.random.default_rng(123)
    table = {}
    for which, ks in (("new", KS_NEW), ("same", KS_SAME)):
        base = score_users(te, proto, which, 0, "pop", P)
        grp = score_users(te, proto, which, 0, "group", P)
        table[which] = {"pop": boot_ci(base, brng), "group (no taps)": boot_ci(grp, brng),
                        "group minus pop": boot_ci(grp - base, brng)}
        for k in ks:
            for mdl in ("fprint", "features", "offsets"):
                acc = score_users(te, proto, which, k, mdl, P)
                table[which][f"{mdl} k={k}"] = boot_ci(acc, brng)
                table[which][f"{mdl} k={k} minus pop"] = boot_ci(acc - base, brng)
        leak = score_users(te, proto, which, 0, "fprint_leaky", P)
        table[which]["DIAGNOSTIC fprint z fitted on eval pairs (leaky upper bound)"] = boot_ci(leak, brng)
        # audience slices: pop vs group on West- and East-Japan test users
        for ew, name in ((0, "east"), (1, "west")):
            sel = demo_te["eastwest"] == ew
            table[which][f"slice {name} n={int(sel.sum())} pop"] = boot_ci(base[sel], brng)
            table[which][f"slice {name} group"] = boot_ci(grp[sel], brng)
    res["test"] = table

    a.output.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
