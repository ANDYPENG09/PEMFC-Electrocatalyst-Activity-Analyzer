import csv
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import numpy as np
import electrochem_calc as legacy
from demo_data import synthetic_cv
from electrochem_analysis import (analyze_batch, analyze_sample, detect_plateau,
    export_analysis, half_wave, kl_fit, RESULT_FIELDS, CV_FIELDS, ORR_FIELDS, SUMMARY_FIELDS)
from electrochem_analysis import load_kl_csv, cv_analysis

ROOT=Path(__file__).resolve().parents[1]


def sample(name="Pt", center=0.85, cv_scale=1.0, cv_points=100):
    e=np.linspace(0.2,1,201)
    j=-6/(1+np.exp((e-center)/0.025))
    ce,cj=synthetic_cv(scale=cv_scale,points_per_sweep=cv_points)
    return dict(sample_id=name,orr=dict(E=e.tolist(),j=j.tolist()),
                n2=dict(E=e.tolist(),j=np.zeros_like(e).tolist()),
                cv=dict(E=ce.tolist(),j=cj.tolist(),scan_rate_V_s=0.02),loading_mg_cm2=0.02,
                metadata=dict(synthetic=True,data_origin="synthetic"))


def kl_data():
    traces=[]
    for rpm in [400,900,1600,2500]:
        jl=1000*0.620*4*96485.33212*(1.9e-5)**(2/3)*0.01**(-1/6)*1.2e-6*np.sqrt(2*np.pi*rpm/60)
        j=-1/(1/10+1/jl)
        traces.append(dict(rpm=rpm,E=[0.895,0.9,0.905],j=[j]*3))
    return dict(traces=traces,potential_V=0.9,D_cm2_s=1.9e-5,nu_cm2_s=0.01,C_mol_cm3=1.2e-6)


class AnalysisTests(unittest.TestCase):
    def test_selected_cv_cycle_matches_browser(self):
        cv = dict(E=[0,.2,.4,.2]*5+[0], j=[v for peak in range(1,6) for v in (0,peak,0,0)]+[0],
                  hupd_range_V=[0,.4], cycle_number=2)
        program = "const a=require('./web/analysis.js');console.log(JSON.stringify(a.cvAnalysis(JSON.parse(process.argv[1]),.02)))"
        for starts in (None, list(range(0,20,2))):
            cv["segment_starts"] = starts
            result = cv_analysis(cv,.02)
            self.assertEqual(result["cycle_number"], 2)
            self.assertAlmostEqual(result["SH_mA_V_cm2"], .4)
            browser = json.loads(subprocess.run(["node","-e",program,json.dumps(cv)],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
            self.assertEqual(browser["cycle_number"], 2)
            self.assertAlmostEqual(browser["ecsa_m2_g"], result["ecsa_m2_g"])
        self.assertAlmostEqual(cv_analysis({**cv,"cycle_number":None},.02)["SH_mA_V_cm2"], 1.)
        with self.assertRaises(ValueError):
            cv_analysis({**cv,"cycle_number":6},.02)

    def test_hupd_measured_bounds_browser_parity(self):
        cv = dict(E=[.052,.057,.2,.394,.398,.4,.2,.052], j=[0,.1,1,.1,.02,.01,-1,-.2],
                  hupd_range_V=[.05,.402], baseline_endpoints_mA_cm2=[0,.2])
        self.assertIsNone(cv_analysis(cv,.02)["ecsa_m2_g"])
        cv["allow_endpoint_trim"] = True
        result = cv_analysis(cv,.02)
        self.assertEqual(result["hupd_requested_range_V"], [.05,.402])
        self.assertEqual(result["hupd_effective_range_V"], [.052,.4])
        self.assertAlmostEqual(result["baseline_endpoints_mA_cm2"][0], .2*.002/.352)
        reference = {**cv, "hupd_range_V":[.052,.4], "baseline_endpoints_mA_cm2":result["baseline_endpoints_mA_cm2"]}
        self.assertAlmostEqual(result["SH_mA_V_cm2"], cv_analysis(reference,.02)["SH_mA_V_cm2"])
        # Gap beyond 100 mV tolerance or <50% overlap is still rejected.
        self.assertIsNone(cv_analysis({**cv, "hupd_range_V":[-.06,.402]},.02)["ecsa_m2_g"])
        self.assertIsNone(cv_analysis({**cv, "hupd_range_V":[.05,.402], "endpoint_trim_V":.001},.02)["ecsa_m2_g"])
        self.assertIsNone(cv_analysis({**cv, "hupd_range_V":[.0,.09]},.02)["ecsa_m2_g"])
        program = "const a=require('./web/analysis.js');console.log(JSON.stringify(a.cvAnalysis(JSON.parse(process.argv[1]),.02)))"
        browser = json.loads(subprocess.run(["node","-e",program,json.dumps(cv)],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertEqual(browser["hupd_effective_range_V"], result["hupd_effective_range_V"])
        self.assertAlmostEqual(browser["ecsa_m2_g"], result["ecsa_m2_g"])

    def test_dense_noisy_and_boundary_overshoot_cv_parity(self):
        # Dense 0.5 mV step starting at 0.08 V with +/-0.3 mV potential jitter across 2 cycles.
        rng = np.random.default_rng(7)
        up = np.linspace(0.08, 1.0, 1841)
        down = np.linspace(0.9995, 0.08, 1840)
        e = np.concatenate([up, down, up, down])
        j_up = 0.05 + 0.4 * np.exp(-((up - 0.16) / 0.06) ** 2)
        j_dn = -0.05 - 0.4 * np.exp(-((down - 0.16) / 0.06) ** 2)
        j = np.concatenate([j_up, j_dn, j_up, j_dn])
        e_noisy = (e + rng.uniform(-0.0003, 0.0003, size=e.size)).tolist()
        cv = dict(E=e_noisy, j=j.tolist(), hupd_range_V=[0.05, 0.4],
                  allow_endpoint_trim=True, cycle_number=2)
        result = cv_analysis(cv, 0.02)
        self.assertIsNotNone(result["ecsa_m2_g"])
        self.assertGreater(result["ecsa_m2_g"], 0)
        self.assertEqual(result["cycle_number"], 2)
        self.assertAlmostEqual(result["hupd_effective_range_V"][0], 0.08, delta=0.001)
        self.assertEqual(result["hupd_effective_range_V"][1], 0.4)
        program = "const fs=require('fs'),a=require('./web/analysis.js');console.log(JSON.stringify(a.cvAnalysis(JSON.parse(fs.readFileSync(0,'utf8')),.02)))"
        browser = json.loads(subprocess.run(["node","-e",program],input=json.dumps(cv),capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertAlmostEqual(browser["ecsa_m2_g"], result["ecsa_m2_g"], places=8)
        self.assertEqual(browser["hupd_effective_range_V"], result["hupd_effective_range_V"])

        # PAAX segment_starts containing trailing final index and slight boundary overshoot.
        overshoot = dict(
            E=[0.055, 0.050, 0.15, 0.402, 0.398, 0.20, 0.055],
            j=[0.0, 0.0, 1.0, 0.0, 0.0, -0.5, 0.0],
            segment_starts=[0, 4, 6],
            hupd_range_V=[0.05, 0.4],
            baseline_mA_cm2=0.0,
        )
        res_over = cv_analysis(overshoot, 0.02)
        self.assertEqual(res_over["hupd_effective_range_V"], [0.05, 0.4])
        self.assertGreater(res_over["SH_mA_V_cm2"], 0)
        js_over = json.loads(subprocess.run(["node","-e",program],input=json.dumps(overshoot),capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertAlmostEqual(js_over["SH_mA_V_cm2"], res_over["SH_mA_V_cm2"], places=10)

        # iR-compensated CV where cathodic HER current at the 0.052 V vertex shifts E_ir[0] above E_ir[1].
        ir_cv = dict(
            E=[0.50, 1.20, 0.0546, 0.0535, 0.058, 0.15, 0.40, 1.20, 0.0546],
            j=[0.1, 0.5, -0.5, 0.05, 0.2, 0.42, 0.16, 0.5, -0.5],
            segment_starts=[0, 1, 2, 7],
            hupd_range_V=[0.05, 0.4],
            allow_endpoint_trim=True,
            cycle_number=2,
        )
        res_ir = cv_analysis(ir_cv, 0.02)
        self.assertEqual(res_ir["hupd_effective_range_V"], [0.0535, 0.4])
        self.assertGreater(res_ir["ecsa_m2_g"], 0)
        js_ir = json.loads(subprocess.run(["node","-e",program],input=json.dumps(ir_cv),capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertEqual(js_ir["hupd_effective_range_V"], res_ir["hupd_effective_range_V"])
        self.assertAlmostEqual(js_ir["ecsa_m2_g"], res_ir["ecsa_m2_g"], places=10)

        # Auto double-layer minimum suggestion matches between Python and JS.
        from electrochem_analysis import suggest_hupd_range
        dl_e = np.linspace(0.052, 0.70, 130)
        dl_j = 0.1 + 0.35 * np.exp(-((dl_e - 0.16) / 0.06) ** 2) + 0.4 * (dl_e - 0.45) ** 2
        dl_cv = dict(E=dl_e.tolist(), j=dl_j.tolist())
        py_sug = suggest_hupd_range(dl_cv)
        self.assertIsNotNone(py_sug)
        self.assertAlmostEqual(py_sug["hupd_range_V"][0], 0.052, places=6)
        self.assertAlmostEqual(py_sug["hupd_range_V"][1], 0.45, delta=0.015)
        sug_prog = "const fs=require('fs'),a=require('./web/analysis.js');console.log(JSON.stringify(a.suggestHupdRange(JSON.parse(fs.readFileSync(0,'utf8')))))"
        js_sug = json.loads(subprocess.run(["node","-e",sug_prog],input=json.dumps(dl_cv),capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertEqual(js_sug["hupd_range_V"], py_sug["hupd_range_V"])
        self.assertAlmostEqual(js_sug["baseline_mA_cm2"], py_sug["baseline_mA_cm2"], places=10)

    def test_example_orr_figure_matches_calculator(self):
        from generate_doc_figures import example_curves
        cv, eo, corrected = example_curves()
        self.assertEqual(len(cv["E"]), 470)
        program = r"""
const fs=require('fs'),a=require('./web/analysis.js'),d=require('./web/example.json');
const source=fs.readFileSync('index.html','utf8');
eval(source.match(/function sgSmooth\(y, win\)\{[\s\S]*?\n\}/)[0]);
const parse=s=>s.trim().split('\n').map(line=>line.trim().split(/\s+/).map(Number));
const n=parse(d.n2),o=parse(d.o2),area=.19625;
let [nx,ny]=a.sweeps(n.map(x=>x[0]),n.map(x=>x[1]*1000/area)).filter(b=>b[0].at(-1)>b[0][0]).at(-1);
[nx,ny]=a.curve(nx,ny);
let [ox,oy]=a.curve(o.map(x=>x[0]),o.map(x=>x[1]*1000/area));
const p=ox.map((e,i)=>({e,j:oy[i]})).filter(p=>p.e>=nx[0]&&p.e<=nx.at(-1));
const result=sgSmooth(p.map(p=>p.j-a.interp(nx,ny,p.e)),7);
console.log(JSON.stringify({x:p.map(p=>p.e),j:result}));
"""
        js=json.loads(subprocess.run(["node","-e",program],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        np.testing.assert_allclose(eo,js["x"],rtol=0,atol=1e-12)
        np.testing.assert_allclose(corrected,js["j"],rtol=1e-12,atol=1e-12)

    def test_sloped_baseline_crossings_and_browser_parity(self):
        cv=dict(E=[0,.1,.2],j=[-1,1.1,-.8],hupd_range_V=[0,.2],
                baseline_endpoints_mA_cm2=[0,.2],scan_rate_V_s=.02)
        result=cv_analysis(cv,.02)
        # Relative to j_baseline=E the signal is [-1,1,-1]: a triangle
        # from .05 to .15 V with height 1 mA/cm² and area .05.
        self.assertAlmostEqual(result["SH_mA_V_cm2"],.05)
        self.assertEqual(result["baseline_endpoints_mA_cm2"],[0,.2])
        self.assertEqual(result["baseline_mA_cm2"],.2)
        program="const a=require('./web/analysis.js');console.log(JSON.stringify(a.cvAnalysis(JSON.parse(process.argv[1]),.02)))"
        js=json.loads(subprocess.run(["node","-e",program,json.dumps(cv)],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertAlmostEqual(js["SH_mA_V_cm2"],result["SH_mA_V_cm2"])
        self.assertAlmostEqual(js["ecsa_m2_g"],result["ecsa_m2_g"])
        self.assertEqual(js["baseline_endpoints_mA_cm2"],result["baseline_endpoints_mA_cm2"])
        horizontal={**cv,"baseline_endpoints_mA_cm2":[0,0]}
        self.assertAlmostEqual(cv_analysis(horizontal,.02)["SH_mA_V_cm2"],cv_analysis({k:v for k,v in {**cv,"baseline_mA_cm2":0}.items() if k!="baseline_endpoints_mA_cm2"},.02)["SH_mA_V_cm2"])
        for bad in [0, [0], [0,float('nan')], [0,.1,.2]]:
            with self.assertRaises(ValueError):
                cv_analysis({**cv,"baseline_endpoints_mA_cm2":bad},.02)
        with self.assertRaises(ValueError):
            cv_analysis({**cv,"baseline_mA_cm2":0},.02)

    def test_hupd_crossings_and_units(self):
        cv=dict(E=[0,.1,.2,.3,.4],j=[-1,1,-1,1,-1],
                hupd_range_V=[0,.4],baseline_mA_cm2=0,scan_rate_V_s=.02)
        result=cv_analysis(cv,.02)
        # Two triangles, each with base 0.1 V and height 1 mA/cm².
        self.assertAlmostEqual(result["SH_mA_V_cm2"],.1)
        self.assertAlmostEqual(result["ecsa_m2_g"],100*.1/(.21*.02*20))
        program="const a=require('./web/analysis.js');console.log(JSON.stringify(a.cvAnalysis(JSON.parse(process.argv[1]),.02)))"
        js=json.loads(subprocess.run(["node","-e",program,json.dumps(cv)],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        self.assertAlmostEqual(js["SH_mA_V_cm2"],.1)
        self.assertAlmostEqual(js["ecsa_m2_g"],result["ecsa_m2_g"])

        old=legacy.ecsa_from_hupd([.05,.2,.4],[0,1,0],.02,area_cm2=.2,loading_ug_cm2=20)
        self.assertAlmostEqual(old["ECSA_cm2"],old["ECSA_m2_per_g"]*20*.2/100)
        self.assertAlmostEqual(old["roughness_factor"],old["ECSA_cm2"]/.2)
        old=legacy.ecsa_from_hupd([.05,.2,.4,.4,.2,.05],[0,1,0,0,-.5,0],.02)
        self.assertAlmostEqual(old["S_fwd_mA_V_per_cm2"],.175)
        self.assertAlmostEqual(old["S_bwd_mA_V_per_cm2"],.0875)
        bounded=legacy.ecsa_from_hupd([0,.1,.3,.5],[0,1,1,0],.02,e_lo=.05,e_hi=.4)
        self.assertAlmostEqual(bounded["S_avg_mA_V_per_cm2"],.3125)
        with self.assertRaises(ValueError):
            legacy.ecsa_from_hupd([.1,.2,.3],[0,1,0],.02,e_lo=.05,e_hi=.4)

    def test_synthetic_cv_has_both_hupd_branches(self):
        e,j=synthetic_cv(lo=.05,hi=1,cycles=1)
        self.assertGreaterEqual(e.min(),.05)
        self.assertLessEqual(e.max(),1)
        self.assertGreater(j[(e>.1)&(e<.2)].max(),.15)
        self.assertLess(j[(e>.1)&(e<.2)].min(),-.15)
        self.assertLess(j[(e>.65)&(e<.8)].min(),-.15)
        demo=synthetic_cv()
        program="const d=require('./web/demo.js');console.log(JSON.stringify(d.cv()))"
        js=json.loads(subprocess.run(["node","-e",program],capture_output=True,text=True,cwd=ROOT,check=True).stdout)
        np.testing.assert_allclose(js["E"],demo[0],atol=1e-12)
        np.testing.assert_allclose(js["j"],demo[1],atol=1e-12)

    def test_known_logistic_metrics(self):
        r=analyze_sample(sample())
        self.assertEqual(r["qc"]["status"],"Good")
        self.assertAlmostEqual(r["metrics"]["jlim_mA_cm2"],-6,places=4)
        self.assertAlmostEqual(r["metrics"]["ehalf_V"],0.85,places=4)
        self.assertAlmostEqual(r["metrics"]["ma_0_9V_A_mg"],6*np.exp(-2)/20,places=5)
        self.assertAlmostEqual(r["metrics"]["tafel_mV_dec"],0.025*np.log(10)*1000,places=3)
        self.assertGreater(r["metrics"]["ecsa_m2_g"],0)

    def test_plateau_spike_and_reversed(self):
        s=sample();s["orr"]["j"][20]=-60
        p=detect_plateau(**dict(E=s["orr"]["E"],j=s["orr"]["j"]))
        self.assertAlmostEqual(p["jlim_mA_cm2"],-6,places=4)
        self.assertGreater(p["std_mA_cm2"],1)
        self.assertAlmostEqual(legacy.half_wave_potential(s["orr"]["E"][::-1],s["orr"]["j"][::-1]),0.85,places=4)

    def test_no_plateau(self):
        e=np.linspace(0.2,1,201)
        for j in [-6*e,-np.ones_like(e)*6,np.zeros_like(e),6/(1+np.exp((e-.85)/.025))]:
            self.assertIsNone(detect_plateau(e,j))
        self.assertTrue(np.isnan(legacy.half_wave_potential(e,-6*e)))

    def test_background_checks(self):
        s=sample();del s["n2"]
        self.assertEqual(analyze_sample(s)["qc"]["status"],"Check recommended")
        s=sample();s["n2"]["E"]=s["n2"]["E"][20:];s["n2"]["j"]=s["n2"]["j"][20:]
        r=analyze_sample(s)
        self.assertEqual(r["qc"]["status"],"Invalid")
        for key in ["ehalf_V","jlim_mA_cm2","ma_0_9V_A_mg","sa_0_9V_mA_cm2_Pt","tafel_mV_dec"]:
            self.assertIsNone(r["metrics"][key])
        self.assertTrue(all(row["j_corrected_mA_cm2"] is None for row in r["processed_orr"]))
        self.assertGreater(r["metrics"]["ecsa_m2_g"],0)

    def test_cv_instability_and_insufficient_cv(self):
        s=sample()
        s["cv"]["j"][400:500]=[2*j for j in s["cv"]["j"][400:500]]
        r=analyze_sample(s)
        self.assertEqual(next(c for c in r["qc"]["checks"] if c["code"]=="cv_stability")["status"],"Check recommended")
        s=sample();del s["cv"]
        self.assertIsNone(analyze_sample(s)["metrics"]["sa_0_9V_mA_cm2_Pt"])

    def test_transport_and_missing_target(self):
        r=analyze_sample(sample(center=.95))
        c=next(c for c in r["qc"]["checks"] if c["code"]=="transport_0_9V")
        self.assertEqual(c["status"],"Check recommended")
        s=sample()
        for key in ["orr","n2"]:
            s[key]["E"]=s[key]["E"][:170];s[key]["j"]=s[key]["j"][:170]
        self.assertIsNone(analyze_sample(s)["metrics"]["ma_0_9V_A_mg"])

    def test_bad_curves_and_duplicate_ids(self):
        for e,j in [([0,0,1],[-1,-1,0]),([0,1,0],[-1,0,-1]),([0,1],[float('nan'),0])]:
            with self.assertRaises(ValueError):detect_plateau(e,j)
        with self.assertRaises(ValueError):analyze_batch([sample(),sample()])
        with self.assertRaises(ValueError):analyze_sample({**sample(),"loading_mg_cm2":0})

    def test_kl_units_and_physical_parameters(self):
        result=kl_fit(**kl_data())
        self.assertAlmostEqual(result["n"],4,places=10)
        self.assertAlmostEqual(result["jk_mA_cm2"],-10,places=10)
        self.assertAlmostEqual(result["r2"],1,places=12)
        self.assertEqual(result["status"],"Good")
        data=kl_data();del data["D_cm2_s"]
        self.assertIsNone(kl_fit(**data)["n"])
        data=kl_data();data["traces"][1]["rpm"]=400
        with self.assertRaises(ValueError):kl_fit(**data)
        data=kl_data();data["potential_V"]=1.1
        with self.assertRaises(ValueError):kl_fit(**data)
        data=kl_data();data["traces"]=data["traces"][:2]
        with self.assertRaises(ValueError):kl_fit(**data)

    def test_export_contract(self):
        s=sample();del s["cv"]
        analysis=analyze_batch([s,sample("PtCo",.87)])
        with tempfile.TemporaryDirectory() as d:
            export_analysis(analysis,d)
            restored=json.loads((Path(d)/"analysis.json").read_text(encoding="utf-8"))
            self.assertEqual(restored["schema_version"],"1.0.0")
            self.assertIsNone(restored["samples"][0]["metrics"]["ecsa_m2_g"])
            for name,fields in [("results.csv",RESULT_FIELDS),("processed_cv.csv",CV_FIELDS),("processed_orr.csv",ORR_FIELDS),("summary.csv",SUMMARY_FIELDS)]:
                with (Path(d)/name).open(encoding="utf-8",newline="") as f:
                    rows=csv.DictReader(f);self.assertEqual(rows.fieldnames,fields);data=list(rows);self.assertGreater(len(data),0)
                    if name=="summary.csv":
                        self.assertIn("metrics",{r["record_type"] for r in data})
                        self.assertIn("cv_point",{r["record_type"] for r in data})
                        self.assertIn("lsv_point",{r["record_type"] for r in data})

    def test_sensitivity_detects_alternative_plateau(self):
        s=sample()
        e=np.array(s["orr"]["E"])
        # A second cathodic plateau of materially different magnitude.
        j=np.array(s["orr"]["j"])
        j[(e>=.5)&(e<=.7)]=-4.5
        s["orr"]["j"]=j.tolist()
        r=analyze_sample(s)
        c=next(c for c in r["qc"]["checks"] if c["code"]=="plateau_sensitivity")
        self.assertEqual(c["status"],"Check recommended")
        self.assertGreater(c["value"]["jlim_relative"],.1)

    def test_kl_csv_and_degenerate_fit(self):
        data=kl_data()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"kl.csv"
            with path.open("w",newline="",encoding="utf-8") as f:
                w=csv.writer(f);w.writerow(["rpm","potential_V_RHE","j_mA_cm2"])
                for t in data["traces"]:
                    w.writerows([t["rpm"],e,j] for e,j in zip(t["E"],t["j"]))
            self.assertEqual(load_kl_csv([path]),data["traces"])
        for t in data["traces"]:t["j"]=[-2]*3
        r=kl_fit(**data)
        self.assertEqual(r["status"],"Invalid")
        self.assertIsNone(r["jk_mA_cm2"])
        self.assertIsNone(r["n"])

    def test_invalid_analysis_settings(self):
        for options in [dict(min_width_V=0),dict(min_points=1),dict(transport_ratio=1),dict(slope_fraction_per_V=float('nan'))]:
            with self.assertRaises(ValueError):analyze_sample({**sample(),"qc_options":options})
        with self.assertRaises(ValueError):analyze_sample({**sample(),"tafel_range_V":[.95,.85]})
        with self.assertRaises(ValueError):kl_fit(kl_data()["traces"],potential_V=float('nan'))

    def test_interpolation_rejects_nonfinite_target(self):
        from electrochem_analysis import interpolate
        for target in [float('nan'),float('inf'),-1,2]:
            self.assertIsNone(interpolate(np.array([0.,1.]),np.array([0.,2.]),target))

    def test_legacy_formulas(self):
        self.assertAlmostEqual(float(legacy.current_to_density(-.001,.2)),-5)
        self.assertAlmostEqual(float(legacy.density_to_current(-5,.2)),-.001)
        e=legacy.v_to_rhe(.1,pH=1)
        self.assertAlmostEqual(float(legacy.rhe_to_v(e,pH=1)),.1)
        self.assertAlmostEqual(float(legacy.ir_correct(.9,-.001,10)),.91)
        self.assertAlmostEqual(float(legacy.koutecky_levich(-2,-6)),-3)
        self.assertAlmostEqual(legacy.kinetic_current_density(-2,-6),3)
        self.assertAlmostEqual(legacy.mass_activity_kinetic(3,.02),.15)
        self.assertAlmostEqual(legacy.specific_activity(3,60,.00002),.25)
        self.assertAlmostEqual(legacy.tafel_slope([.8,.86],[10,1]),-60)
        s=sample();self.assertGreater(len(legacy.extract_cv_cycles(s["cv"]["E"],s["cv"]["j"])),1)
        self.assertEqual(len(legacy.select_stable_cycle(s["cv"]["E"],s["cv"]["j"])),2)
        self.assertGreater(legacy.ecsa_from_hupd([.05,.2,.4],[1,2,1],.02,loading_ug_cm2=20)["ECSA_m2_per_g"],0)

    def test_javascript_python_parity(self):
        invalid=sample("Invalid N2");invalid["n2"]["E"]=invalid["n2"]["E"][20:];invalid["n2"]["j"]=invalid["n2"]["j"][20:]
        payload=dict(samples=[sample(),sample("PtCo",.87),invalid],kl=kl_data())
        program="const fs=require('fs'),a=require('./web/analysis.js'),p=JSON.parse(fs.readFileSync(0,'utf8'));const r=a.analyzeBatch(p.samples);r.kl=a.klFit(p.kl.traces,p.kl.potential_V,p.kl.D_cm2_s,p.kl.nu_cm2_s,p.kl.C_mol_cm3);console.log(JSON.stringify(r));"
        result=subprocess.run(["node","-e",program],input=json.dumps(payload),text=True,capture_output=True,cwd=ROOT,check=True)
        js=json.loads(result.stdout);py=analyze_batch(payload["samples"]);py["kl"]=kl_fit(**payload["kl"])
        def compare(a,b,path="root"):
            if isinstance(a,dict):
                self.assertEqual(set(a),set(b),path)
                for k in a:compare(a[k],b[k],path+"."+k)
            elif isinstance(a,list):
                self.assertEqual(len(a),len(b),path)
                for i,(x,y) in enumerate(zip(a,b)):compare(x,y,path+f"[{i}]")
            elif isinstance(a,(float,int)) and not isinstance(a,bool):self.assertAlmostEqual(a,b,places=8,msg=path)
            else:self.assertEqual(a,b,path)
        compare(py,js)


if __name__=="__main__":unittest.main()
