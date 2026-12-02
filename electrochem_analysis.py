"""Offline ORR workbench. Currents: mA/cm2; potentials: V vs RHE.

QC thresholds are screening heuristics, not certification criteria. Missing
metrics serialize as null. Legacy formula APIs remain in electrochem_calc.
"""
from __future__ import annotations
import csv
import json
from pathlib import Path
import numpy as np

SCHEMA_VERSION = "1.0.0"
RESULT_FIELDS = ["sample_id", "ecsa_m2_g", "ehalf_V", "jlim_mA_cm2",
                 "ma_0_9V_A_mg", "sa_0_9V_mA_cm2_Pt", "tafel_mV_dec", "qc_status"]
CV_FIELDS = ["sample_id", "point_index", "potential_V_RHE", "j_mA_cm2"]
ORR_FIELDS = ["sample_id", "point_index", "potential_V_RHE", "j_raw_mA_cm2",
              "j_background_mA_cm2", "j_corrected_mA_cm2", "in_plateau"]
SUMMARY_FIELDS = ["record_type", "sample_id", "point_index", "potential_V_RHE", "j_mA_cm2",
                  "j_raw_mA_cm2", "j_background_mA_cm2", "j_corrected_mA_cm2", "in_plateau",
                  "ecsa_m2_g", "ehalf_V", "jlim_mA_cm2", "ma_0_9V_A_mg",
                  "sa_0_9V_mA_cm2_Pt", "tafel_mV_dec", "qc_status"]
DEFAULTS = dict(min_width_V=0.08, min_points=7, slope_fraction_per_V=0.15,
                max_gap_V=0.025, transport_ratio=0.8, stability_fraction=0.05,
                sensitivity_fraction=0.1)


def validate_options(cfg):
    if any(not isinstance(v,(int,float)) or not np.isfinite(v) or v<=0 for v in cfg.values()):
        raise ValueError("QC thresholds must be finite and positive")
    if cfg["min_points"]<3 or int(cfg["min_points"])!=cfg["min_points"] or cfg["transport_ratio"]>=1:
        raise ValueError("Use min_points >=3 and transport_ratio <1")


def curve(E, j):
    """Validate a single sweep; normalize descending input without mixing CV branches."""
    x, y = np.asarray(E, float), np.asarray(j, float)
    if x.ndim != 1 or y.ndim != 1 or len(x) != len(y) or len(x) < 2:
        raise ValueError("A curve needs at least two paired points")
    if not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ValueError("Curve contains non-finite data")
    d = np.diff(x)
    if np.all(d < 0):
        return x[::-1], y[::-1]
    if not np.all(d > 0):
        raise ValueError("Use one monotonic sweep with unique potentials")
    return x, y


def interpolate(x, y, target, max_gap=0.025):
    if not np.isfinite(target) or not len(x) or target < x[0] or target > x[-1]:
        return None
    k = int(np.searchsorted(x, target))
    if k < len(x) and abs(x[k] - target) < 1e-12:
        return float(y[k])
    if k == 0 or x[k] - x[k-1] > max_gap:
        return None
    return float(np.interp(target, x, y))


def detect_plateau(E, j, **options):
    """Contiguous low-derivative cathodic region; never fall back to min(j).

    Five-point running medians suppress isolated spikes for detection only.
    Statistics use original points. Require >=60% of robust cathodic amplitude,
    a resolved rising wave, and no acquisition gaps inside a candidate.
    """
    cfg = {**DEFAULTS, **options}
    validate_options(cfg)
    x, y = curve(E, j)
    smooth = np.array([np.median(y[max(0, i-2):i+3]) for i in range(len(y))])
    amplitude = -float(np.quantile(smooth, 0.1))
    if amplitude <= 0 or np.max(smooth) - np.min(smooth) < 0.3 * amplitude:
        return None
    derivative = np.empty(len(x))
    for i in range(len(x)):
        a, b = max(0, i-2), min(len(x)-1, i+2)
        derivative[i] = (smooth[b]-smooth[a])/(x[b]-x[a])
    mask = (np.abs(derivative) <= amplitude * cfg["slope_fraction_per_V"]) & (smooth < -0.6*amplitude)
    candidates, start = [], None
    for i in range(len(x)+1):
        eligible = i < len(x) and mask[i]
        gap = i > 0 and i < len(x) and x[i]-x[i-1] > cfg["max_gap_V"]
        if start is not None and (not eligible or gap):
            end = i-1
            if end-start+1 >= cfg["min_points"] and x[end]-x[start] >= cfg["min_width_V"]:
                values = y[start:end+1]
                med = float(np.median(values))
                candidates.append(dict(start_V=float(x[start]), end_V=float(x[end]),
                    jlim_mA_cm2=med, mad_mA_cm2=float(np.median(np.abs(values-med))),
                    std_mA_cm2=float(np.std(values)), count=len(values)))
            start = None
        if eligible and start is None:
            start = i
    if not candidates:
        return None
    best = max(candidates, key=lambda c: c["end_V"]-c["start_V"])
    return {**best, "candidates": candidates, "method": "contiguous_low_derivative_median"}


def half_wave(E, j, jlim):
    x, y = curve(E, j)
    if jlim is None or not np.isfinite(jlim) or jlim >= 0:
        return None
    target = jlim/2
    for i in range(len(x)-1):
        if y[i] <= target < y[i+1] and x[i+1]-x[i] <= DEFAULTS["max_gap_V"]:
            return float(x[i]+(target-y[i])*(x[i+1]-x[i])/(y[i+1]-y[i]))
    return None


def kinetic(j, jl):
    if j is None or jl is None or j >= 0 or jl >= 0 or abs(j) >= abs(jl):
        return None
    return abs(j)*abs(jl)/(abs(jl)-abs(j))


def sweeps(E, j):
    x, y = np.asarray(E, float), np.asarray(j, float)
    if len(x) != len(y) or len(x) < 2 or not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ValueError("Invalid CV points")
    span = float(np.max(x) - np.min(x))
    if span <= 0:
        return []
    hyst = min(0.015, span * 0.05)
    vals = x.tolist()
    out = []
    start = direction = 0
    min_val = max_val = extreme_val = vals[0]
    min_idx = max_idx = extreme_idx = 0
    for i in range(1, len(vals)):
        v = vals[i]
        if direction == 0:
            if v < min_val:
                min_val, min_idx = v, i
            if v > max_val:
                max_val, max_idx = v, i
            if v - min_val >= hyst:
                direction, start, extreme_val, extreme_idx = 1, min_idx, v, i
            elif max_val - v >= hyst:
                direction, start, extreme_val, extreme_idx = -1, max_idx, v, i
        elif direction == 1:
            if v >= extreme_val:
                extreme_val, extreme_idx = v, i
            elif extreme_val - v >= hyst:
                if extreme_idx - start + 1 >= 3:
                    out.append((x[start:extreme_idx + 1], y[start:extreme_idx + 1]))
                start, direction, extreme_val, extreme_idx = extreme_idx, -1, v, i
        else:
            if v <= extreme_val:
                extreme_val, extreme_idx = v, i
            elif v - extreme_val >= hyst:
                if extreme_idx - start + 1 >= 3:
                    out.append((x[start:extreme_idx + 1], y[start:extreme_idx + 1]))
                start, direction, extreme_val, extreme_idx = extreme_idx, 1, v, i
    if direction != 0 and len(vals) - start >= 3:
        out.append((x[start:], y[start:]))
    return out


def _cv_segments(potentials, currents, starts):
    if len(potentials) != len(currents) or len(potentials) < 2 or not (
            np.isfinite(potentials).all() and np.isfinite(currents).all()):
        raise ValueError("Invalid CV points")
    if not isinstance(starts, list) or not starts:
        return sweeps(potentials, currents)
    n = len(potentials)
    if not all(type(s) is int and 0 <= s < n and (not i or s > starts[i - 1]) for i, s in enumerate(starts)):
        return sweeps(potentials, currents)
    idx = starts[:-1] if starts[-1] == n - 1 else list(starts)
    if not idx:
        return sweeps(potentials, currents)
    if idx[0] != 0:
        idx = [0] + idx
    if len(idx) < 2:
        return sweeps(potentials, currents)
    return [(potentials[start:end + 1], currents[start:end + 1])
            for start, end in zip(idx, idx[1:] + [n - 1])]


def _anodic_sweep(x, y):
    max_idx = int(np.argmax(x))
    min_idx = int(np.argmin(x[:max_idx + 1]))
    sub_x, sub_y = x[min_idx:max_idx + 1], y[min_idx:max_idx + 1]
    keep = np.r_[True, sub_x[1:] > np.maximum.accumulate(sub_x[:-1])]
    return sub_x[keep], sub_y[keep]


def hupd_region(x, y, lo, hi, baseline):
    """Positive area over a horizontal or linearly sloped baseline.

    A two-element baseline specifies current density at the two integration
    limits. Insert exact crossings of the piecewise-linear curve and baseline.
    """
    base = np.asarray(baseline, dtype=float)
    if base.ndim == 0:
        base = np.repeat(base, 2)
    if base.shape != (2,) or not np.isfinite(base).all():
        raise ValueError("CV baseline requires one value or two finite endpoint values")
    def baseline_at(potential):
        return base[0] + (base[1] - base[0]) * (potential - lo) / (hi - lo)
    knots = np.r_[lo, x[(x > lo) & (x < hi)], hi]
    values = np.interp(knots, x, y)
    xx, yy = [], []
    for i, (potential, current) in enumerate(zip(knots, values)):
        if i:
            previous = yy[-1] - baseline_at(xx[-1])
            following = current - baseline_at(potential)
            if previous * following < 0:
                crossing = xx[-1] + (potential - xx[-1]) * (-previous) / (following - previous)
                xx.append(crossing)
                yy.append(baseline_at(crossing))
        xx.append(float(potential))
        yy.append(float(current))
    xx, yy = np.asarray(xx), np.asarray(yy)
    background = baseline_at(xx)
    upper = np.maximum(background, yy)
    delta = upper - background
    area = float(np.sum(np.diff(xx) * (delta[1:] + delta[:-1]) / 2))
    return xx, yy, upper, area


def cv_analysis(cv, loading):
    """Integrate the selected cycle's anodic sweep when a cycle is specified."""
    if not cv:
        return dict(ecsa_m2_g=None, stability_fraction=None, anodic_sweeps=0)
    requested_lo, requested_hi = cv.get("hupd_range_V", [0.05, 0.4])
    rate, q = cv.get("scan_rate_V_s", 0.02), cv.get("q_mC_cm2", 0.21)
    trim_tol = cv.get("endpoint_trim_V", 0.1)
    if trim_tol is None:
        trim_tol = 0.1
    if (not np.isfinite([rate, q, requested_lo, requested_hi, trim_tol]).all() or
            rate <= 0 or q <= 0 or requested_lo >= requested_hi or trim_tol < 0):
        raise ValueError("Invalid CV integration parameters")
    potentials, currents = np.asarray(cv["E"], float), np.asarray(cv["j"], float)
    segments = _cv_segments(potentials, currents, cv.get("segment_starts"))
    cycle_number = cv.get("cycle_number")
    cycle_indices = None
    if cycle_number is not None:
        cycles = []
        for i in range(0, len(segments)-1, 2):
            a, b = segments[i][0], segments[i+1][0]
            if (a[-1]-a[0])*(b[-1]-b[0]) < 0 and a[-1] == b[0]:
                cycles.append((i, i+1))
        if type(cycle_number) is not int or not 1 <= cycle_number <= len(cycles):
            raise ValueError("Selected CV cycle unavailable")
        cycle_indices = cycles[cycle_number-1]
    fields = {"cycle_number":cycle_number} if cycle_indices else {}
    branches = []
    requested_span = requested_hi - requested_lo
    for index, (x, y) in enumerate(segments):
        if x[-1] <= x[0]:
            continue
        xs, ys = _anodic_sweep(x, y)
        min_v, max_v = float(xs[0]), float(xs[-1])
        lo, hi = max(min_v, requested_lo), min(max_v, requested_hi)
        if lo >= hi:
            continue
        if min_v > requested_lo or max_v < requested_hi:
            if cv.get("allow_endpoint_trim") is not True:
                continue
            if (min_v - requested_lo > trim_tol + 1e-12 or
                    requested_hi - max_v > trim_tol + 1e-12 or
                    (hi - lo) < 0.5 * requested_span - 1e-12):
                continue
        branches.append((xs, ys, lo, hi, index))
    selected = (next((branch for branch in branches if branch[-1] in cycle_indices), None)
                if cycle_indices else (branches[-1] if branches else None))
    if selected is None:
        return dict(ecsa_m2_g=None, stability_fraction=None, anodic_sweeps=0, **fields)
    x, y, lo, hi, _ = selected
    if "baseline_endpoints_mA_cm2" in cv and "baseline_mA_cm2" in cv:
        raise ValueError("Specify one CV baseline, not both horizontal and sloped")
    baseline = cv.get("baseline_endpoints_mA_cm2", cv.get("baseline_mA_cm2", float(np.interp(hi,x,y))))
    if ("baseline_endpoints_mA_cm2" in cv and np.asarray(baseline).shape != (2,)) or (
            "baseline_mA_cm2" in cv and np.asarray(baseline).ndim != 0):
        raise ValueError("CV baseline must match the selected mode")
    if np.asarray(baseline).shape == (2,) and (lo, hi) != (requested_lo, requested_hi):
        start, end = baseline
        baseline = [start + (end-start)*(e-requested_lo)/(requested_hi-requested_lo) for e in (lo, hi)]
    _, _, _, sh = hupd_region(x, y, lo, hi, baseline)
    endpoints = np.asarray(baseline, dtype=float)
    if endpoints.ndim == 0:
        endpoints = np.repeat(endpoints, 2)
    stability = None
    if len(branches) >= 2:
        a, b = (branch[:2] for branch in branches[-2:])
        start, end = max(a[0][0], b[0][0]), min(a[0][-1], b[0][-1])
        if start < end:
            grid = np.linspace(start, end, 101)
            ya,yb = np.interp(grid,*a),np.interp(grid,*b)
            scale = max(float(np.sqrt(np.mean(yb**2))), 1e-12)
            stability = float(np.sqrt(np.mean((ya-yb)**2))/scale)
    return dict(ecsa_m2_g=100*sh/(q*rate*loading*1000) if loading and sh > 0 else None,
                stability_fraction=stability, anodic_sweeps=len(branches),
                SH_mA_V_cm2=sh, baseline_mA_cm2=float(endpoints[1]),
                baseline_endpoints_mA_cm2=endpoints.tolist(),
                hupd_requested_range_V=[requested_lo, requested_hi], hupd_effective_range_V=[lo, hi], **fields)


def suggest_hupd_range(cv, dl_range_V=(0.3, 0.55), min_lower_V=0.05):
    """Suggest Hupd bounds using the 5-point-median double-layer minimum in dl_range_V."""
    if not cv:
        return None
    dl_lo, dl_hi = dl_range_V
    if not np.isfinite([dl_lo, dl_hi, min_lower_V]).all() or dl_lo >= dl_hi:
        raise ValueError("Invalid double-layer search range")
    potentials, currents = np.asarray(cv["E"], float), np.asarray(cv["j"], float)
    segments = _cv_segments(potentials, currents, cv.get("segment_starts"))
    anodic = [seg for seg in segments if seg[0][-1] > seg[0][0]]
    cycle_number = cv.get("cycle_number")
    cycle_indices = None
    if cycle_number is not None:
        cycles = []
        for i in range(0, len(segments) - 1, 2):
            a, b = segments[i][0], segments[i + 1][0]
            if (a[-1] - a[0]) * (b[-1] - b[0]) < 0 and a[-1] == b[0]:
                cycles.append((i, i + 1))
        if type(cycle_number) is not int or not 1 <= cycle_number <= len(cycles):
            raise ValueError("Selected CV cycle unavailable")
        cycle_indices = cycles[cycle_number - 1]
    chosen = None
    if cycle_indices is not None:
        seg = next((segments[i] for i in cycle_indices if segments[i][0][-1] > segments[i][0][0]), None)
        if seg is not None:
            chosen = _anodic_sweep(seg[0], seg[1])
    else:
        for seg in reversed(anodic):
            cand = _anodic_sweep(seg[0], seg[1])
            if np.any((cand[0] >= dl_lo) & (cand[0] <= dl_hi)) and float(cand[0][0]) < dl_hi:
                chosen = cand
                break
        if chosen is None and anodic:
            chosen = _anodic_sweep(anodic[-1][0], anodic[-1][1])
    if chosen is None:
        return None
    xs, ys = chosen
    smooth = np.array([float(np.median(ys[max(0, i - 2):i + 3])) for i in range(len(ys))])
    best = None
    for i, e in enumerate(xs):
        if dl_lo <= e <= dl_hi and (best is None or smooth[i] < smooth[best]):
            best = i
    if best is None:
        return None
    hi = float(xs[best])
    lo = max(float(min_lower_V), float(xs[0]))
    if lo >= hi:
        return None
    fields = {"cycle_number": cycle_number} if cycle_indices else {}
    return dict(hupd_range_V=[lo, hi], baseline_mA_cm2=float(ys[best]),
                measured_range_V=[float(xs[0]), float(xs[-1])],
                dl_search_range_V=[float(dl_lo), float(dl_hi)], **fields)


def fit_line(x, y):
    x,y = np.asarray(x,float),np.asarray(y,float)
    dx,dy=x-x.mean(),y-y.mean()
    if len(x)<2 or np.sum(dx*dx)<1e-24:
        raise ValueError("Insufficient independent fit points")
    slope=float(np.sum(dx*dy)/np.sum(dx*dx))
    intercept=float(y.mean()-slope*x.mean())
    total=float(np.sum(dy*dy))
    r2=1-float(np.sum((y-(slope*x+intercept))**2))/total if total>1e-24 else None
    return dict(slope=slope, intercept=intercept, r2=r2)


def kl_fit(traces, potential_V=0.9, D_cm2_s=None, nu_cm2_s=None, C_mol_cm3=None):
    """Signed cathodic 1/j fit, omega=2*pi*rpm/60. jk signed; n positive.

    At least three distinct positive speeds are required. Transport constants
    use cm-based units; factor 1000 converts the Levich A/cm2 into mA/cm2.
    """
    if not np.isfinite(potential_V):
        raise ValueError("K-L potential must be finite")
    rpm, currents = [], []
    for trace in traces:
        speed=float(trace["rpm"])
        if not np.isfinite(speed) or speed<=0 or speed in rpm:
            raise ValueError("K-L requires distinct positive rpm")
        x,y=curve(trace["E"],trace["j"])
        current=interpolate(x,y,potential_V)
        if current is None or current>=0:
            raise ValueError("K-L needs a covered potential and negative ORR current at every rpm")
        rpm.append(speed)
        currents.append(current)
    if len(rpm)<3:
        raise ValueError("K-L requires at least three distinct rpm")
    xs=(2*np.pi*np.array(rpm)/60)**-0.5
    ys=1/np.array(currents)
    fit=fit_line(xs,ys)
    valid=fit["slope"] < -1e-12 and fit["intercept"] < -1e-12
    reasons=[] if valid else ["Nonphysical slope/intercept; jk and n unavailable"]
    if fit["r2"] is None or fit["r2"]<0.98:
        reasons.append("K-L R2 below 0.98 or undefined")
    n=None
    params=[D_cm2_s,nu_cm2_s,C_mol_cm3]
    if any(p is not None and (not np.isfinite(p) or p<=0) for p in params):
        raise ValueError("Transport parameters must be finite and positive")
    if valid and all(p is not None for p in params):
        n=1/(abs(fit["slope"])*1000*0.620*96485.33212*D_cm2_s**(2/3)*nu_cm2_s**(-1/6)*C_mol_cm3)
        if n>4.2 or n<1:
            reasons.append("Estimated ORR electron number outside 1–4.2; review assumptions")
    elif not all(p is not None for p in params):
        reasons.append("n unavailable: supply D, kinematic viscosity and oxygen concentration")
    return dict(**fit, potential_V=potential_V, jk_mA_cm2=1/fit["intercept"] if valid else None,
                n=n, rpm=rpm, j_mA_cm2=currents, omega_inv_sqrt=xs.tolist(),
                inverse_j=ys.tolist(), status="Invalid" if not valid else "Check recommended" if reasons else "Good",
                reasons=reasons, D_cm2_s=D_cm2_s,nu_cm2_s=nu_cm2_s,C_mol_cm3=C_mol_cm3)


def analyze_sample(sample):
    """Input: sample_id, orr:{E,j}, optional n2/cv, loading_mg_cm2, metadata.

    Use legacy v_to_rhe/ir_correct before this API if raw potentials need correction.
    Store the correction settings in metadata. Never extrapolate background.
    """
    sid=str(sample["sample_id"])
    cfg={**DEFAULTS, **sample.get("qc_options",{})}
    validate_options(cfg)
    loading=sample.get("loading_mg_cm2")
    if loading is not None and (not np.isfinite(loading) or loading<=0):
        raise ValueError("Pt loading must be finite and positive")
    x,raw=curve(sample["orr"]["E"],sample["orr"]["j"])
    checks=[]
    def check(code,status,reason,value=None):
        checks.append(dict(code=code,status=status,reason=reason,value=value))
    bg=None
    if sample.get("n2"):
        nx,ny=curve(sample["n2"]["E"],sample["n2"]["j"])
        values=[interpolate(nx,ny,e) for e in x]
        if any(v is None for v in values):
            check("n2_background","Invalid","N2 does not cover the full O2 sweep without gaps")
        else:
            bg=np.array(values)
            check("n2_background","Good","N2 background subtracted")
    else:
        check("n2_background","Check recommended","N2 background unavailable; ORR remains uncorrected")
    y=raw-bg if bg is not None else raw.copy()
    background_invalid=bool(sample.get("n2")) and bg is None
    plateau=None if background_invalid else detect_plateau(x,y,**cfg)
    jl=plateau["jlim_mA_cm2"] if plateau else None
    check("plateau","Good" if plateau else "Invalid",
          "Continuous low-derivative cathodic plateau detected" if plateau else "No resolved diffusion plateau; no min(j) fallback",plateau)
    cv=cv_analysis(sample.get("cv"),loading)
    stability=cv["stability_fraction"]
    check("cv_stability","Good" if stability is not None and stability<=cfg["stability_fraction"] else "Check recommended",
          "Last two comparable anodic sweeps RMS difference" if stability is not None else "At least two complete anodic sweeps required",stability)
    j09=interpolate(x,y,0.9)
    ratio=abs(j09/jl) if j09 is not None and jl else None
    jk=kinetic(j09,jl)
    check("transport_0_9V","Invalid" if jk is None else "Check recommended" if ratio>=cfg["transport_ratio"] else "Good",
          "0.9 V missing, wrong current sign, or |j| >= |jlim|" if jk is None else "|j(0.9V)| / |jlim|; review at >=0.8",ratio)
    variants=[]
    if plateau:
        vals=y[(x>=plateau["start_V"])&(x<=plateau["end_V"])]
        variants=[float(np.quantile(vals,q)) for q in (0.1,0.9)]
        for factor in (0.5,1.5):
            alt=detect_plateau(x,y,**{**cfg,"slope_fraction_per_V":cfg["slope_fraction_per_V"]*factor})
            if alt:
                variants.extend(c["jlim_mA_cm2"] for c in alt["candidates"])
    jl_sens=max((abs(v-jl)/abs(jl) for v in variants),default=None)
    ks=[kinetic(j09,v) for v in variants]
    ma_sens=max((abs(k-jk)/jk for k in ks if k is not None),default=None) if jk else None
    singular=bool(ks) and any(k is None for k in ks)
    check("plateau_sensitivity","Invalid" if singular else "Good" if ma_sens is not None and max(jl_sens,ma_sens)<=cfg["sensitivity_fraction"] else "Check recommended",
          "Compare plateau P10/P90 and derivative thresholds x0.5/x1.5; MA sensitivity equals jk sensitivity",
          dict(jlim_relative=jl_sens,ma_relative=ma_sens,singular=singular))
    ecsa=cv["ecsa_m2_g"]
    if loading is None or ecsa is None:
        check("normalization","Check recommended","MA requires Pt loading; SA requires positive Hupd ECSA")
    ehalf=half_wave(x,y,jl)
    check("ehalf","Good" if ehalf is not None else "Invalid","Half-plateau rising crossing" if ehalf is not None else "Half-wave crossing not resolved")
    lo,hi=sample.get("tafel_range_V",[0.85,0.95])
    if not np.isfinite([lo,hi]).all() or lo>=hi:
        raise ValueError("Invalid Tafel potential range")
    tx,ty=[],[]
    for e,j in zip(x,y):
        k=kinetic(j,jl)
        if lo<=e<=hi and k and abs(j/jl)<cfg["transport_ratio"]:
            tx.append(float(np.log10(k)));ty.append(float(e))
    tf=None
    if len(tx)>=5 and max(tx)-min(tx)>=0.3:
        fit=fit_line(tx,ty)
        if fit["slope"]<0:
            tf={**fit,"slope_mV_dec":abs(fit["slope"])*1000,"count":len(tx),"range_V":[lo,hi]}
    check("tafel","Good" if tf and tf["r2"] is not None and tf["r2"]>=0.98 else "Check recommended",
          "Kinetic-current Tafel fit; >=5 points and >=0.3 decades required",tf)
    if plateau and plateau["std_mA_cm2"]/abs(jl)>0.05:
        check("plateau_dispersion","Check recommended","Plateau standard deviation exceeds 5% of |jlim|")
    status="Invalid" if any(c["status"]=="Invalid" for c in checks) else "Check recommended" if any(c["status"]=="Check recommended" for c in checks) else "Good"
    metrics=dict(ecsa_m2_g=ecsa,ehalf_V=ehalf,jlim_mA_cm2=jl,
                 ma_0_9V_A_mg=jk/1000/loading if jk and loading else None,
                 sa_0_9V_mA_cm2_Pt=jk/(ecsa*loading*10) if jk and ecsa and loading else None,
                 tafel_mV_dec=tf["slope_mV_dec"] if tf else None)
    processed_orr=[dict(zip(ORR_FIELDS,[sid,i,float(e),float(raw[i]),float(bg[i]) if bg is not None else None,None if background_invalid else float(y[i]),bool(plateau and plateau["start_V"]<=e<=plateau["end_V"])])) for i,e in enumerate(x)]
    processed_cv=[dict(zip(CV_FIELDS,[sid,i,float(e),float(j)])) for i,(e,j) in enumerate(zip(sample.get("cv",{}).get("E",[]),sample.get("cv",{}).get("j",[])))]
    return dict(sample_id=sid,metrics=metrics,qc=dict(status=status,checks=checks),plateau=plateau,
                cv=cv,tafel=tf,metadata=sample.get("metadata",{}),
                settings=dict(loading_mg_cm2=loading,qc_options=cfg,tafel_range_V=[lo,hi],
                              cv={k:v for k,v in sample.get("cv",{}).items() if k not in ("E","j")}),
                processed_cv=processed_cv,processed_orr=processed_orr)


def analyze_batch(samples):
    ids=[str(s["sample_id"]) for s in samples]
    if not ids or any(not s.strip() for s in ids) or len(set(ids))!=len(ids):
        raise ValueError("Provide nonempty, unique sample IDs")
    results=[analyze_sample(s) for s in samples]
    return dict(schema_version=SCHEMA_VERSION,units=dict(potential="V vs RHE",current_density="mA/cm2",loading="mgPt/cm2"),samples=results)


def summary_rows(analysis):
    """Rows for the final human-readable CSV: metrics plus exact CV/LSV plotted points."""
    rows=[]
    for s in analysis["samples"]:
        rows.append(dict(record_type="metrics",sample_id=s["sample_id"],**s["metrics"],qc_status=s["qc"]["status"]))
        for r in s["processed_cv"]:
            rows.append(dict(record_type="cv_point",sample_id=s["sample_id"],point_index=r["point_index"],
                             potential_V_RHE=r["potential_V_RHE"],j_mA_cm2=r["j_mA_cm2"]))
        for r in s["processed_orr"]:
            rows.append(dict(record_type="lsv_point",sample_id=s["sample_id"],point_index=r["point_index"],
                             potential_V_RHE=r["potential_V_RHE"],j_mA_cm2=r["j_corrected_mA_cm2"],
                             j_raw_mA_cm2=r["j_raw_mA_cm2"],j_background_mA_cm2=r["j_background_mA_cm2"],
                             j_corrected_mA_cm2=r["j_corrected_mA_cm2"],in_plateau=r["in_plateau"]))
    return rows


def export_analysis(analysis, directory):
    """Stable, UTF-8 files. Null JSON values and empty CSV cells mean unavailable."""
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    (directory/"analysis.json").write_text(json.dumps(analysis,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    tables={"results.csv":(RESULT_FIELDS,[dict(sample_id=s["sample_id"],**s["metrics"],qc_status=s["qc"]["status"]) for s in analysis["samples"]]),
            "processed_cv.csv":(CV_FIELDS,[r for s in analysis["samples"] for r in s["processed_cv"]]),
            "processed_orr.csv":(ORR_FIELDS,[r for s in analysis["samples"] for r in s["processed_orr"]]),
            "summary.csv":(SUMMARY_FIELDS,summary_rows(analysis))}
    for name,(fields,rows) in tables.items():
        with (directory/name).open("w",newline="",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=fields)
            writer.writeheader();writer.writerows(rows)


def plot_comparison(analysis):
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for s in analysis["samples"]:
        for ax,key,ykey in [(axes[0],"processed_cv","j_mA_cm2"),(axes[1],"processed_orr","j_corrected_mA_cm2")]:
            rows=s[key]
            if rows:
                ax.plot([r["potential_V_RHE"] for r in rows],[r[ykey] for r in rows],label=s["sample_id"])
    for ax,title in zip(axes,["CV comparison","ORR comparison"]):
        ax.set(xlabel="E (V vs RHE)",ylabel="j (mA/cm²)",title=title)
        if ax.lines: ax.legend()
    fig.tight_layout()
    return fig


def load_kl_csv(paths):
    """Combine CSVs with rpm,potential_V_RHE,j_mA_cm2 columns into trace objects."""
    groups={}
    for path in paths:
        with Path(path).open(encoding="utf-8-sig",newline="") as f:
            reader=csv.DictReader(f)
            if not {"rpm","potential_V_RHE","j_mA_cm2"}.issubset(reader.fieldnames or []):
                raise ValueError("K-L CSV requires rpm,potential_V_RHE,j_mA_cm2")
            for row in reader:
                rpm=float(row["rpm"])
                trace=groups.setdefault(rpm,dict(rpm=rpm,E=[],j=[]))
                trace["E"].append(float(row["potential_V_RHE"]))
                trace["j"].append(float(row["j_mA_cm2"]))
    return list(groups.values())


def plot_kl(result):
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(6,4))
    x=np.array(result["omega_inv_sqrt"])
    ax.scatter(x,result["inverse_j"],label="Measured")
    ax.plot(x,result["slope"]*x+result["intercept"],label="Linear fit")
    ax.set(xlabel="omega^(-1/2) (rad/s)^(-1/2)",ylabel="1/j (cm²/mA)",title="Koutecky–Levich")
    ax.legend();fig.tight_layout()
    return fig


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",help="JSON object with samples and optional kl")
    parser.add_argument("--output",default="analysis_output")
    parser.add_argument("--plot",action="store_true")
    parser.add_argument("--kl-csv",nargs="+",help="Import multi-rpm CSV files; optional kl parameters come from input JSON")
    args=parser.parse_args()
    payload=json.loads(Path(args.input).read_text(encoding="utf-8"))
    result=analyze_batch(payload["samples"])
    kl_options=dict(payload.get("kl",{}))
    if args.kl_csv:
        kl_options["traces"]=load_kl_csv(args.kl_csv)
    if kl_options:
        result["kl"]=kl_fit(**kl_options)
    export_analysis(result,args.output)
    if args.plot:
        plot_comparison(result).savefig(Path(args.output)/"comparison.png",dpi=180)
        if "kl" in result:
            plot_kl(result["kl"]).savefig(Path(args.output)/"kl_fit.png",dpi=180)
    print(f"Exported {len(result['samples'])} samples to {args.output}")


if __name__=="__main__":
    main()
