/* Pure offline analysis core. Keep numerical rules aligned with electrochem_analysis.py. */
const ECAnalysis = (() => {
  const defaults = {min_width_V:0.08,min_points:7,slope_fraction_per_V:0.15,max_gap_V:0.025,
    transport_ratio:0.8,stability_fraction:0.05,sensitivity_fraction:0.1};
  const resultFields=['sample_id','ecsa_m2_g','ehalf_V','jlim_mA_cm2','ma_0_9V_A_mg','sa_0_9V_mA_cm2_Pt','tafel_mV_dec','qc_status'];
  const cvFields=['sample_id','point_index','potential_V_RHE','j_mA_cm2'];
  const orrFields=['sample_id','point_index','potential_V_RHE','j_raw_mA_cm2','j_background_mA_cm2','j_corrected_mA_cm2','in_plateau'];
  const summaryFields=['record_type','sample_id','point_index','potential_V_RHE','j_mA_cm2','j_raw_mA_cm2','j_background_mA_cm2','j_corrected_mA_cm2','in_plateau','ecsa_m2_g','ehalf_V','jlim_mA_cm2','ma_0_9V_A_mg','sa_0_9V_mA_cm2_Pt','tafel_mV_dec','qc_status'];
  const mean=a=>a.reduce((s,v)=>s+v,0)/a.length;
  function quantile(a,q){const b=[...a].sort((a,b)=>a-b),p=(b.length-1)*q,k=Math.floor(p);return b[k]+(b[Math.min(k+1,b.length-1)]-b[k])*(p-k);}
  const median=a=>quantile(a,0.5);
  function validateOptions(cfg){if(Object.values(cfg).some(v=>!Number.isFinite(v)||v<=0))throw Error('QC thresholds must be finite and positive');if(!Number.isInteger(cfg.min_points)||cfg.min_points<3||cfg.transport_ratio>=1)throw Error('Use min_points >=3 and transport_ratio <1');}
  function curve(E,j){
    if(!Array.isArray(E)||!Array.isArray(j)||E.length!==j.length||E.length<2||![...E,...j].every(Number.isFinite)) throw Error('A curve needs finite paired points');
    if(E.slice(1).every((v,i)=>v<E[i])) return [[...E].reverse(),[...j].reverse()];
    if(!E.slice(1).every((v,i)=>v>E[i])) throw Error('Use one monotonic sweep with unique potentials');
    return [[...E],[...j]];
  }
  function interp(x,y,t,gap=0.025){
    if(!Number.isFinite(t)||!x.length||t<x[0]||t>x.at(-1))return null;
    // Binary search keeps background interpolation O(n log n), rather than O(n²).
    let lo=0,hi=x.length-1;
    while(lo<hi){const mid=(lo+hi)>>>1;if(x[mid]<t)lo=mid+1;else hi=mid;}
    const k=lo;
    if(Math.abs(x[k]-t)<1e-12)return y[k];
    if(k===0||x[k]-x[k-1]>gap)return null;
    return y[k-1]+(t-x[k-1])*(y[k]-y[k-1])/(x[k]-x[k-1]);
  }
  function plateau(E,j,options={}){
    const cfg={...defaults,...options},[x,y]=curve(E,j);
    validateOptions(cfg);
    const smooth=y.map((_,i)=>median(y.slice(Math.max(0,i-2),i+3)));
    const amplitude=-quantile(smooth,0.1);
    if(amplitude<=0||smooth.reduce((a,b)=>Math.max(a,b),-Infinity)-smooth.reduce((a,b)=>Math.min(a,b),Infinity)<0.3*amplitude)return null;
    const mask=smooth.map((v,i)=>{const a=Math.max(0,i-2),b=Math.min(x.length-1,i+2);return Math.abs((smooth[b]-smooth[a])/(x[b]-x[a]))<=amplitude*cfg.slope_fraction_per_V&&v< -0.6*amplitude;});
    const candidates=[];let start=null;
    for(let i=0;i<=x.length;i++){
      const eligible=i<x.length&&mask[i],gap=i>0&&i<x.length&&x[i]-x[i-1]>cfg.max_gap_V;
      if(start!==null&&(!eligible||gap)){
        const end=i-1;
        if(end-start+1>=cfg.min_points&&x[end]-x[start]>=cfg.min_width_V){
          const vals=y.slice(start,end+1),med=median(vals),avg=mean(vals);
          candidates.push({start_V:x[start],end_V:x[end],jlim_mA_cm2:med,mad_mA_cm2:median(vals.map(v=>Math.abs(v-med))),std_mA_cm2:Math.sqrt(mean(vals.map(v=>(v-avg)**2))),count:vals.length});
        }start=null;
      }if(eligible&&start===null)start=i;
    }
    if(!candidates.length)return null;
    const best=candidates.reduce((a,b)=>b.end_V-b.start_V>a.end_V-a.start_V?b:a);
    return {...best,candidates,method:'contiguous_low_derivative_median'};
  }
  function halfWave(E,j,jl){
    const [x,y]=curve(E,j);if(jl===null||!Number.isFinite(jl)||jl>=0)return null;
    for(let i=0;i<x.length-1;i++)if(y[i]<=jl/2&&jl/2<y[i+1]&&x[i+1]-x[i]<=defaults.max_gap_V)return x[i]+(jl/2-y[i])*(x[i+1]-x[i])/(y[i+1]-y[i]);
    return null;
  }
  function kinetic(j,jl){return j===null||jl===null||j>=0||jl>=0||Math.abs(j)>=Math.abs(jl)?null:Math.abs(j)*Math.abs(jl)/(Math.abs(jl)-Math.abs(j));}
  function sweeps(x,y){
    if(x.length!==y.length||x.length<2||!x.every(Number.isFinite)||!y.every(Number.isFinite))throw Error('Invalid CV points');
    let lo=x[0],hi=x[0];
    for(let i=1;i<x.length;i++){if(x[i]<lo)lo=x[i];if(x[i]>hi)hi=x[i];}
    const span=hi-lo;
    if(span<=0)return [];
    const hyst=Math.min(0.015,span*0.05);
    const out=[];
    let start=0,direction=0,minVal=x[0],minIdx=0,maxVal=x[0],maxIdx=0,extremeVal=x[0],extremeIdx=0;
    for(let i=1;i<x.length;i++){
      const v=x[i];
      if(direction===0){
        if(v<minVal){minVal=v;minIdx=i;}
        if(v>maxVal){maxVal=v;maxIdx=i;}
        if(v-minVal>=hyst){direction=1;start=minIdx;extremeVal=v;extremeIdx=i;}
        else if(maxVal-v>=hyst){direction=-1;start=maxIdx;extremeVal=v;extremeIdx=i;}
      }else if(direction===1){
        if(v>=extremeVal){extremeVal=v;extremeIdx=i;}
        else if(extremeVal-v>=hyst){
          if(extremeIdx-start+1>=3)out.push([x.slice(start,extremeIdx+1),y.slice(start,extremeIdx+1)]);
          start=extremeIdx;direction=-1;extremeVal=v;extremeIdx=i;
        }
      }else{
        if(v<=extremeVal){extremeVal=v;extremeIdx=i;}
        else if(v-extremeVal>=hyst){
          if(extremeIdx-start+1>=3)out.push([x.slice(start,extremeIdx+1),y.slice(start,extremeIdx+1)]);
          start=extremeIdx;direction=1;extremeVal=v;extremeIdx=i;
        }
      }
    }
    if(direction!==0&&x.length-start>=3)out.push([x.slice(start),y.slice(start)]);
    return out;
  }
  function cvSegments(x,y,starts){
    if(x.length!==y.length||x.length<2||!x.every(Number.isFinite)||!y.every(Number.isFinite))throw Error('Invalid CV points');
    if(!Array.isArray(starts)||!starts.length)return sweeps(x,y);
    let idx=starts.filter(i=>Number.isInteger(i)&&i>=0&&i<x.length);
    if(idx.length!==starts.length||!idx.every((v,k)=>!k||v>idx[k-1]))return sweeps(x,y);
    if(idx.at(-1)===x.length-1)idx=idx.slice(0,-1);
    if(!idx.length)return sweeps(x,y);
    if(idx[0]!==0)idx=[0,...idx];
    if(idx.length<2)return sweeps(x,y);
    return idx.map((start,i)=>{
      const end=(idx[i+1]??(x.length-1))+1;
      return [x.slice(start,end),y.slice(start,end)];
    });
  }
  const isAnodic=([x])=>x.at(-1)>x[0];
  function anodicSweep(x,y){
    let maxIdx=0;
    for(let i=1;i<x.length;i++)if(x[i]>x[maxIdx])maxIdx=i;
    let minIdx=0;
    for(let i=1;i<=maxIdx;i++)if(x[i]<x[minIdx])minIdx=i;
    const xs=[x[minIdx]],ys=[y[minIdx]];
    for(let i=minIdx+1;i<=maxIdx;i++){
      if(x[i]>xs.at(-1)){xs.push(x[i]);ys.push(y[i]);}
    }
    return [xs,ys];
  }
  function pairCycles(segments){
    const cycles=[];
    for(let i=0;i+1<segments.length;i+=2){
      const first=segments[i],second=segments[i+1];
      const [a]=first,[b]=second;
      if((a.at(-1)-a[0])*(b.at(-1)-b[0])<0&&a.at(-1)===b[0])cycles.push([first,second]);
    }
    return cycles;
  }
  function cvCycles(x,y,starts){return pairCycles(cvSegments(x,y,starts));}
  // Insert exact baseline crossings before clipping, so the shaded polygon and
  // its trapezoidal area match the positive part of the measured line segments.
  function hupdRegion(x,y,lo,hi,baseline){
    const ends=Array.isArray(baseline)?baseline:[baseline,baseline];
    if(ends.length!==2||!ends.every(Number.isFinite))throw Error('CV baseline requires one value or two finite endpoint values');
    const baseAt=e=>ends[0]+(ends[1]-ends[0])*(e-lo)/(hi-lo);
    const points=[lo,...x.filter(v=>v>lo&&v<hi),hi],px=[],current=[];
    for(let i=0;i<points.length;i++){
      const value=interp(x,y,points[i],Infinity);
      if(i){
        const previous=current.at(-1)-baseAt(px.at(-1)), next=value-baseAt(points[i]);
        if(previous*next<0){
          const crossing=px.at(-1)+(points[i]-px.at(-1))*(-previous)/(next-previous);
          px.push(crossing);current.push(baseAt(crossing));
        }
      }
      px.push(points[i]);current.push(value);
    }
    const background=px.map(baseAt),upper=current.map((v,i)=>Math.max(background[i],v));
    let area=0;
    for(let i=1;i<px.length;i++)area+=(px[i]-px[i-1])*(upper[i]-background[i]+upper[i-1]-background[i-1])/2;
    return {x:px,current,upper,baseline:background,area};
  }
  function cvAnalysis(cv,loading,details){
    const empty={ecsa_m2_g:null,stability_fraction:null,anodic_sweeps:0};if(!cv)return empty;
    const [requestedLo,requestedHi]=cv.hupd_range_V||[0.05,0.4],rate=cv.scan_rate_V_s??0.02,q=cv.q_mC_cm2??0.21;
    const trimTol=cv.endpoint_trim_V??0.1;
    if(![rate,q,requestedLo,requestedHi,trimTol].every(Number.isFinite)||rate<=0||q<=0||requestedLo>=requestedHi||trimTol<0)throw Error('Invalid CV integration parameters');
    const segments=cvSegments(cv.E,cv.j,cv.segment_starts),anodic=segments.filter(isAnodic);
    const cycleNumber=cv.cycle_number??null;
    const cycle=cycleNumber===null?null:pairCycles(segments)[cycleNumber-1];
    if(cycleNumber!==null&&(!Number.isInteger(cycleNumber)||!cycle))throw Error('Selected CV cycle unavailable / 所选 CV 圈次不存在');
    if(details&&cycle)details.cycle=cycle;
    const branches=[],requestedSpan=requestedHi-requestedLo;
    let bestOverlap=0;
    for(const segment of anodic){
      const [xs,ys]=anodicSweep(segment[0],segment[1]);
      const min=xs[0],max=xs.at(-1),lo=Math.max(min,requestedLo),hi=Math.min(max,requestedHi);
      if(details&&(!cycle||cycle.includes(segment))&&hi-lo>=bestOverlap){
        bestOverlap=hi-lo;
        details.measuredRange=[min,max];
        if(hi>lo)details.overlap=[lo,hi];
      }
      if(lo>=hi)continue;
      if(min>requestedLo||max<requestedHi){
        if(cv.allow_endpoint_trim!==true)continue;
        if(min-requestedLo>trimTol+1e-12||requestedHi-max>trimTol+1e-12||(hi-lo)<0.5*requestedSpan-1e-12)continue;
      }
      branches.push({x:xs,y:ys,lo,hi,segment});
    }
    const selected=cycle?branches.find(branch=>cycle.includes(branch.segment)):branches.at(-1);
    if(details&&!details.measuredRange){
      const sweep=cycle?cycle.find(isAnodic):anodic.at(-1);
      if(sweep){const [xs]=anodicSweep(sweep[0],sweep[1]);details.measuredRange=[xs[0],xs.at(-1)];}
    }
    if(!selected)return {...empty,...(cycle?{cycle_number:cycleNumber}:{})};
    if(Object.hasOwn(cv,'baseline_endpoints_mA_cm2')&&Object.hasOwn(cv,'baseline_mA_cm2'))throw Error('Specify one CV baseline, not both horizontal and sloped');
    const {x,y,lo,hi}=selected;
    let baseline=Object.hasOwn(cv,'baseline_endpoints_mA_cm2')?cv.baseline_endpoints_mA_cm2:Object.hasOwn(cv,'baseline_mA_cm2')?cv.baseline_mA_cm2:interp(x,y,hi,Infinity);
    if((Object.hasOwn(cv,'baseline_endpoints_mA_cm2')&&!Array.isArray(baseline))||(Object.hasOwn(cv,'baseline_mA_cm2')&&Array.isArray(baseline)))throw Error('CV baseline must match the selected mode');
    const trimmed=lo!==requestedLo||hi!==requestedHi;
    if(trimmed&&Array.isArray(baseline)&&baseline.length===2){
      const [start,end]=baseline;
      baseline=[lo,hi].map(e=>start+(end-start)*(e-requestedLo)/(requestedHi-requestedLo));
    }
    const region=hupdRegion(x,y,lo,hi,baseline),sh=region.area;
    if(details)details.region=region;
    const endpoints=Array.isArray(baseline)?[...baseline]:[baseline,baseline];
    let stability=null;
    if(branches.length>=2){const [a,b]=branches.slice(-2),l=Math.max(a.x[0],b.x[0]),h=Math.min(a.x.at(-1),b.x.at(-1));if(l<h){const grid=Array.from({length:101},(_,i)=>l+(h-l)*i/100),ya=grid.map(v=>interp(a.x,a.y,v,Infinity)),yb=grid.map(v=>interp(b.x,b.y,v,Infinity));stability=Math.sqrt(mean(ya.map((v,i)=>(v-yb[i])**2)))/Math.max(Math.sqrt(mean(yb.map(v=>v*v))),1e-12);}}
    return {ecsa_m2_g:loading&&sh>0?100*sh/(q*rate*loading*1000):null,stability_fraction:stability,anodic_sweeps:branches.length,SH_mA_V_cm2:sh,baseline_mA_cm2:endpoints[1],baseline_endpoints_mA_cm2:endpoints,hupd_requested_range_V:[requestedLo,requestedHi],hupd_effective_range_V:[lo,hi],...(cycle?{cycle_number:cycleNumber}:{})};
  }
  function suggestHupdRange(cv,options={}){
    if(!cv)return null;
    const [dlLo,dlHi]=options.dl_range_V||[0.3,0.55],minLower=options.min_lower_V??0.05;
    if(![dlLo,dlHi,minLower].every(Number.isFinite)||dlLo>=dlHi)throw Error('Invalid double-layer search range');
    const segments=cvSegments(cv.E,cv.j,cv.segment_starts),anodic=segments.filter(isAnodic);
    const cycleNumber=cv.cycle_number??null;
    const cycle=cycleNumber===null?null:pairCycles(segments)[cycleNumber-1];
    if(cycleNumber!==null&&(!Number.isInteger(cycleNumber)||!cycle))throw Error('Selected CV cycle unavailable / 所选 CV 圈次不存在');
    let chosen=null;
    if(cycle){
      const seg=cycle.find(isAnodic);
      if(seg)chosen=anodicSweep(seg[0],seg[1]);
    }else{
      for(let i=anodic.length-1;i>=0;i--){
        const cand=anodicSweep(anodic[i][0],anodic[i][1]);
        if(cand[0].some(e=>e>=dlLo&&e<=dlHi)&&cand[0][0]<dlHi){chosen=cand;break;}
      }
      if(!chosen&&anodic.length)chosen=anodicSweep(anodic.at(-1)[0],anodic.at(-1)[1]);
    }
    if(!chosen)return null;
    const [xs,ys]=chosen;
    const smooth=ys.map((_,i)=>median(ys.slice(Math.max(0,i-2),i+3)));
    let best=-1;
    for(let i=0;i<xs.length;i++){
      if(xs[i]>=dlLo&&xs[i]<=dlHi&&(best===-1||smooth[i]<smooth[best]))best=i;
    }
    if(best===-1)return null;
    const hi=xs[best],lo=Math.max(minLower,xs[0]);
    if(lo>=hi)return null;
    return {hupd_range_V:[lo,hi],baseline_mA_cm2:ys[best],measured_range_V:[xs[0],xs.at(-1)],dl_search_range_V:[dlLo,dlHi],...(cycle?{cycle_number:cycleNumber}:{})};
  }
  function fitLine(x,y){
    const mx=mean(x),my=mean(y),den=x.reduce((s,v)=>s+(v-mx)**2,0);if(x.length<2||den<1e-24)throw Error('Insufficient independent fit points');
    const slope=x.reduce((s,v,i)=>s+(v-mx)*(y[i]-my),0)/den,intercept=my-slope*mx,total=y.reduce((s,v)=>s+(v-my)**2,0);
    return {slope,intercept,r2:total>1e-24?1-y.reduce((s,v,i)=>s+(v-slope*x[i]-intercept)**2,0)/total:null};
  }
  function klFit(traces,potential_V=0.9,D_cm2_s=null,nu_cm2_s=null,C_mol_cm3=null){
    if(!Number.isFinite(potential_V))throw Error('K-L potential must be finite');
    const rpm=[],currents=[];
    for(const t of traces){if(!Number.isFinite(t.rpm)||t.rpm<=0||rpm.includes(t.rpm))throw Error('K-L requires distinct positive rpm');const [x,y]=curve(t.E,t.j),j=interp(x,y,potential_V);if(j===null||j>=0)throw Error('K-L needs a covered potential and negative ORR current at every rpm');rpm.push(t.rpm);currents.push(j);}
    if(rpm.length<3)throw Error('K-L requires at least three distinct rpm');
    const xs=rpm.map(v=>(2*Math.PI*v/60)**-0.5),ys=currents.map(v=>1/v),fit=fitLine(xs,ys),valid=fit.slope< -1e-12&&fit.intercept< -1e-12,reasons=valid?[]:['Nonphysical slope/intercept; jk and n unavailable'];
    if(fit.r2===null||fit.r2<0.98)reasons.push('K-L R2 below 0.98 or undefined');
    let n=null;const params=[D_cm2_s,nu_cm2_s,C_mol_cm3];
    if(params.some(v=>v!==null&&(!Number.isFinite(v)||v<=0)))throw Error('Transport parameters must be finite and positive');
    if(valid&&params.every(v=>v!==null)){n=1/(Math.abs(fit.slope)*1000*0.620*96485.33212*D_cm2_s**(2/3)*nu_cm2_s**(-1/6)*C_mol_cm3);if(n>4.2||n<1)reasons.push('Estimated ORR electron number outside 1–4.2; review assumptions');}
    else if(params.some(v=>v===null))reasons.push('n unavailable: supply D, kinematic viscosity and oxygen concentration');
    return {...fit,potential_V,jk_mA_cm2:valid?1/fit.intercept:null,n,rpm,j_mA_cm2:currents,omega_inv_sqrt:xs,inverse_j:ys,status:!valid?'Invalid':reasons.length?'Check recommended':'Good',reasons,D_cm2_s,nu_cm2_s,C_mol_cm3};
  }
  function analyzeSample(sample){
    const sid=String(sample.sample_id),cfg={...defaults,...sample.qc_options},loading=sample.loading_mg_cm2??null;
    validateOptions(cfg);
    if(loading!==null&&(!Number.isFinite(loading)||loading<=0))throw Error('Pt loading must be finite and positive');
    const [x,raw]=curve(sample.orr.E,sample.orr.j),checks=[];
    const check=(code,status,reason,value=null)=>checks.push({code,status,reason,value});let bg=null;
    if(sample.n2){const [nx,ny]=curve(sample.n2.E,sample.n2.j),values=x.map(e=>interp(nx,ny,e));if(values.some(v=>v===null))check('n2_background','Invalid','N2 does not cover the full O2 sweep without gaps');else{bg=values;check('n2_background','Good','N2 background subtracted');}}
    else check('n2_background','Check recommended','N2 background unavailable; ORR remains uncorrected');
    const backgroundInvalid=!!sample.n2&&!bg;
    const y=raw.map((v,i)=>v-(bg?bg[i]:0)),p=backgroundInvalid?null:plateau(x,y,cfg),jl=p?p.jlim_mA_cm2:null;
    check('plateau',p?'Good':'Invalid',p?'Continuous low-derivative cathodic plateau detected':'No resolved diffusion plateau; no min(j) fallback',p);
    const cv=cvAnalysis(sample.cv,loading),stability=cv.stability_fraction;
    check('cv_stability',stability!==null&&stability<=cfg.stability_fraction?'Good':'Check recommended',stability!==null?'Last two comparable anodic sweeps RMS difference':'At least two complete anodic sweeps required',stability);
    const j09=interp(x,y,0.9),ratio=j09!==null&&jl?Math.abs(j09/jl):null,jk=kinetic(j09,jl);
    check('transport_0_9V',jk===null?'Invalid':ratio>=cfg.transport_ratio?'Check recommended':'Good',jk===null?'0.9 V missing, wrong current sign, or |j| >= |jlim|':'|j(0.9V)| / |jlim|; review at >=0.8',ratio);
    const variants=[];
    if(p){const vals=y.filter((_,i)=>x[i]>=p.start_V&&x[i]<=p.end_V);variants.push(quantile(vals,0.1),quantile(vals,0.9));for(const f of [0.5,1.5]){const alt=plateau(x,y,{...cfg,slope_fraction_per_V:cfg.slope_fraction_per_V*f});if(alt)variants.push(...alt.candidates.map(c=>c.jlim_mA_cm2));}}
    const jlSens=variants.length?Math.max(...variants.map(v=>Math.abs(v-jl)/Math.abs(jl))):null,ks=variants.map(v=>kinetic(j09,v)),goodKs=ks.filter(v=>v!==null),maSens=jk&&goodKs.length?Math.max(...goodKs.map(v=>Math.abs(v-jk)/jk)):null,singular=ks.length>0&&ks.some(v=>v===null);
    check('plateau_sensitivity',singular?'Invalid':maSens!==null&&Math.max(jlSens,maSens)<=cfg.sensitivity_fraction?'Good':'Check recommended','Compare plateau P10/P90 and derivative thresholds x0.5/x1.5; MA sensitivity equals jk sensitivity',{jlim_relative:jlSens,ma_relative:maSens,singular});
    const ecsa=cv.ecsa_m2_g;if(loading===null||ecsa===null)check('normalization','Check recommended','MA requires Pt loading; SA requires positive Hupd ECSA');
    const ehalf=halfWave(x,y,jl);check('ehalf',ehalf!==null?'Good':'Invalid',ehalf!==null?'Half-plateau rising crossing':'Half-wave crossing not resolved');
    const [lo,hi]=sample.tafel_range_V||[0.85,0.95],tx=[],ty=[];
    if(![lo,hi].every(Number.isFinite)||lo>=hi)throw Error('Invalid Tafel potential range');
    x.forEach((e,i)=>{const k=kinetic(y[i],jl);if(lo<=e&&e<=hi&&k&&Math.abs(y[i]/jl)<cfg.transport_ratio){tx.push(Math.log10(k));ty.push(e);}});
    let tf=null;if(tx.length>=5&&Math.max(...tx)-Math.min(...tx)>=0.3){const fit=fitLine(tx,ty);if(fit.slope<0)tf={...fit,slope_mV_dec:Math.abs(fit.slope)*1000,count:tx.length,range_V:[lo,hi]};}
    check('tafel',tf&&tf.r2!==null&&tf.r2>=0.98?'Good':'Check recommended','Kinetic-current Tafel fit; >=5 points and >=0.3 decades required',tf);
    if(p&&p.std_mA_cm2/Math.abs(jl)>0.05)check('plateau_dispersion','Check recommended','Plateau standard deviation exceeds 5% of |jlim|');
    const status=checks.some(c=>c.status==='Invalid')?'Invalid':checks.some(c=>c.status==='Check recommended')?'Check recommended':'Good';
    const metrics={ecsa_m2_g:ecsa,ehalf_V:ehalf,jlim_mA_cm2:jl,ma_0_9V_A_mg:jk&&loading?jk/1000/loading:null,sa_0_9V_mA_cm2_Pt:jk&&ecsa&&loading?jk/(ecsa*loading*10):null,tafel_mV_dec:tf?tf.slope_mV_dec:null};
    const row=(fields,vals)=>Object.fromEntries(fields.map((k,i)=>[k,vals[i]]));
    return {sample_id:sid,metrics,qc:{status,checks},plateau:p,cv,tafel:tf,metadata:sample.metadata||{},settings:{loading_mg_cm2:loading,qc_options:cfg,tafel_range_V:[lo,hi],cv:Object.fromEntries(Object.entries(sample.cv||{}).filter(([k])=>!['E','j'].includes(k)))},
      processed_cv:(sample.cv?.E||[]).map((e,i)=>row(cvFields,[sid,i,e,sample.cv.j[i]])),
      processed_orr:x.map((e,i)=>row(orrFields,[sid,i,e,raw[i],bg?bg[i]:null,backgroundInvalid?null:y[i],!!(p&&p.start_V<=e&&e<=p.end_V)]))};
  }
  function analyzeBatch(samples){const ids=samples.map(s=>String(s.sample_id));if(!ids.length||ids.some(s=>!s.trim())||new Set(ids).size!==ids.length)throw Error('Provide nonempty, unique sample IDs');return {schema_version:'1.0.0',units:{potential:'V vs RHE',current_density:'mA/cm2',loading:'mgPt/cm2'},samples:samples.map(analyzeSample)};}
  function csv(fields,rows){const cell=v=>v===null||v===undefined?'':typeof v==='boolean'?(v?'True':'False'):'"'+String(v).replaceAll('"','""')+'"';return [fields.join(','),...rows.map(r=>fields.map(k=>cell(r[k])).join(','))].join('\r\n')+'\r\n';}
  function summaryRows(analysis){
    const rows=[];
    for(const s of analysis.samples){
      rows.push({record_type:'metrics',sample_id:s.sample_id,...s.metrics,qc_status:s.qc.status});
      s.processed_cv.forEach(r=>rows.push({record_type:'cv_point',sample_id:s.sample_id,point_index:r.point_index,potential_V_RHE:r.potential_V_RHE,j_mA_cm2:r.j_mA_cm2}));
      s.processed_orr.forEach(r=>rows.push({record_type:'lsv_point',sample_id:s.sample_id,point_index:r.point_index,potential_V_RHE:r.potential_V_RHE,j_mA_cm2:r.j_corrected_mA_cm2,j_raw_mA_cm2:r.j_raw_mA_cm2,j_background_mA_cm2:r.j_background_mA_cm2,j_corrected_mA_cm2:r.j_corrected_mA_cm2,in_plateau:r.in_plateau}));
    }
    return rows;
  }
  function exports(analysis){return {'analysis.json':JSON.stringify(analysis,null,2),'results.csv':csv(resultFields,analysis.samples.map(s=>({sample_id:s.sample_id,...s.metrics,qc_status:s.qc.status}))),'processed_cv.csv':csv(cvFields,analysis.samples.flatMap(s=>s.processed_cv)),'processed_orr.csv':csv(orrFields,analysis.samples.flatMap(s=>s.processed_orr)),'summary.csv':csv(summaryFields,summaryRows(analysis))};}
  return {defaults,plateau,halfWave,kinetic,curve,interp,sweeps,cvCycles,hupdRegion,cvAnalysis,suggestHupdRange,klFit,analyzeSample,analyzeBatch,exports,resultFields,summaryFields,summaryRows};
})();
if(typeof module!=='undefined')module.exports=ECAnalysis;
