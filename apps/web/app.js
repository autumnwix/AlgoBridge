/** AlgoBridge EX001 Guest UI — no build step and no third-party JS dependencies. */
'use strict';

const $ = (id) => document.getElementById(id);
const escapeHtml = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const PHASES = [
  {key:'understand', name:'Understand', subtitle:'Read the question'},
  {key:'constraints', name:'Model', subtitle:'Find inputs and limits'},
  {key:'pattern', name:'Explore', subtitle:'Try a selection'},
  {key:'compare', name:'Compare', subtitle:'Test a simple rule'},
  {key:'strategy', name:'Choose', subtitle:'Pick an algorithm'},
  {key:'skeleton', name:'Build', subtitle:'Write and trace the DP'},
  {key:'reflect', name:'Apply', subtitle:'Try a new condition'},
];
const ATTEMPT_KEY = 'algobridge.ex001.guest.v2';
const state = {session:null, view:null, pending:false, lastResult:null, selected:[], order:null, trace:null, toastTimer:null};

async function api(path, {method='GET', body=null}={}) {
  const headers = {};
  if (body !== null) headers['Content-Type'] = 'application/json';
  if (state.session) headers['X-Attempt-Token'] = state.session.attempt_token;
  const response = await fetch(path, {method,headers,body:body===null?undefined:JSON.stringify(body), cache:'no-store'});
  const content = await response.json().catch(()=>({detail:'Unable to decode response'}));
  if (!response.ok) {
    const err = new Error(typeof content.detail === 'string' ? content.detail : JSON.stringify(content.detail||'Request failed'));
    err.status = response.status;
    throw err;
  }
  return content;
}

function toast(message) {
  const node = $('toast');
  node.textContent = message;
  node.hidden = false;
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(()=> node.hidden = true, 5500);
}
function busy(on, message='') {
  state.pending = on;
  $('actionStatus').textContent = message;
  $('submitBtn').disabled = on || !getResponse() || Boolean(state.lastResult?.accepted);
  const stage = state.view?.stage;
  $('hintBtn').disabled = on || !stage || stage.hints.length >= stage.hint_count || Boolean(state.lastResult?.accepted);
  $('supportBtn').disabled = on || !stage?.can_complete_with_support || Boolean(state.lastResult?.accepted);
  $('continueBtn').disabled = on;
  $('startBtn').disabled = on;
}

async function start() {
  try {
    busy(true);
    const session = await api('/api/attempts', {method:'POST',body:{exercise_key:'EX001'}});
    state.session = session;
    localStorage.setItem(ATTEMPT_KEY, JSON.stringify(session));
    state.lastResult = null;
    await refresh();
  } catch(e){toast('Could not start: '+e.message)} finally{busy(false)}
}
async function refresh() {
  if (!state.session) { showWelcome(); return; }
  try {
    const view = await api(`/api/attempts/${encodeURIComponent(state.session.attempt_id)}`);
    state.view = view;
    state.lastResult = null;
    state.selected = [];
    state.order = null;
    state.trace = null;
    render();
    // Move keyboard focus to the next step after navigation or resume.
    if (view.status!=='completed') $('stageTitle').focus({preventScroll:true});
    if (view.trace_available) loadTrace();
  } catch(e) {
    if ([403,404,410].includes(e.status)) {
      localStorage.removeItem(ATTEMPT_KEY);
      state.session = null;
      state.view = null;
      showWelcome();
      toast('Your guest session is no longer available. Start a new attempt.');
    } else {
      toast('Could not load practice: '+e.message);
    }
  }
}
function showWelcome(){
  $('welcome').hidden = false;
  $('exerciseView').hidden = true;
  $('completeView').hidden = true;
  $('restartTop').hidden = true;
  renderNav(0,0);
}
function renderNav(stageIndex, completedTasks){
  const ranges = state.view?.phase_ranges || [{key:'understand', start:0, end:1}];
  $('phaseNav').innerHTML = PHASES.map((p,i)=>{
    const r = ranges.find(x=>x.key===p.key);
    const status = !r ? 'locked' : stageIndex>=r.end?'done':stageIndex>=r.start?'active':'locked';
    return `<div class="phase-item ${status}" ${status==='active'?'aria-current="step"':''}>
      <div class="phase-index">${status==='done'?'✓':String(i+1).padStart(2,'0')}</div>
      <div><strong>${escapeHtml(p.name)}</strong><small>${escapeHtml(p.subtitle)}</small></div>
    </div>`;
  }).join('');
  $('sidebarProgress').style.width = `${Math.max(0,Math.min(100,completedTasks/(state.view?.progress.total_tasks||15)*100))}%`;
  $('sidebarProgressText').textContent = `${completedTasks} / ${state.view?.progress.total_tasks||15} activities`;
}
function render(){
  if (!state.view) {showWelcome();return}
  const view=state.view;
  $('welcome').hidden=true;
  $('restartTop').hidden=false;
  renderNav(view.stage_index,view.progress.completed_tasks);
  $('problemDescription').textContent = view.exercise.problem.statement;
  if (view.status==='completed') {renderComplete();return}
  $('completeView').hidden=true;
  $('exerciseView').hidden=false;
  const s=view.stage,t=view.current_task;
  $('phaseCrumb').textContent=PHASES.find(x=>x.key===s.phase)?.name||s.phase;
  $('stageCrumb').textContent=s.stage_key;
  $('phaseCaption').textContent=`STAGE ${view.stage_index+1} OF ${view.total_stages}`;
  $('stageBadge').textContent=`${s.phase.toUpperCase()} · ${s.stage_key}`;
  $('stageTitle').textContent=s.title;
  $('stagePrompt').textContent=s.prompt;
  $('progressBar').setAttribute('aria-valuemax',view.progress.total_tasks);
  $('progressBar').setAttribute('aria-valuenow',view.progress.completed_tasks);
  $('progressBarFill').style.width=`${view.progress.completed_tasks/view.progress.total_tasks*100}%`;
  $('taskLabel').textContent=`ACTIVITY ${view.progress.completed_tasks+1} OF ${view.progress.total_tasks}`;
  $('taskCounter').textContent=`Task ${s.task_index+1} of ${s.task_count}`;
  $('taskPrompt').textContent=t.prompt;
  $('feedback').hidden=true;
  $('continueBtn').hidden=true;
  $('submitBtn').hidden=false;
  $('actionStatus').textContent='';
  renderControls();
  renderHints();
  $('visualPanel').hidden=true;
  $('problemTip').textContent=view.algorithm_name?'Tip: Use your model to build the dynamic programming solution.':'Tip: Read the goal and limits before choosing a method.';
}
// Render only the current task's public configuration. Never put answer keys here.
function renderControls() {
  const t=state.view?.current_task;
  if (!t) return;
  const c=t.config,root=$('taskControls');
  let html='';
  const opts=(values, mode='radio', name='answer')=>values.map(x=>`
    <label class="option"><input type="${mode}" name="${escapeHtml(name)}" value="${escapeHtml(x.id)}" ${mode==='checkbox'?'':'required'}/><span>${escapeHtml(x.label)}</span></label>`).join('');
  const dropdown=(key,choices,label=key)=>`<select class="select-input" data-map-key="${escapeHtml(key)}" aria-label="${escapeHtml(label)}">
     <option value="">Choose an answer</option>${choices.map(o=>`<option value="${escapeHtml(o.id)}">${escapeHtml(o.label)}</option>`).join('')}</select>`;
  if(t.type==='single_choice') html=opts(c.options);
  else if(t.type==='multiple_choice') html=opts(c.options,'checkbox','multichoice');
  else if(['classification','matching','algorithm_comparison'].includes(t.type)){
    const src=t.type==='algorithm_comparison'?c.candidates:c.items;
    const targets=t.type==='matching'?c.targets:c.categories;
    html=`<p class="form-note">Classify each item. All rows are required.</p>`+src.map(item=>`<div class="field-row"><label>${escapeHtml(item.label)}</label>${dropdown(item.id,targets,item.label)}</div>`).join('');
  } else if(t.type==='formula_slots'){
    html=`<p class="form-note">Build the expression using the available structured choices.</p>`+c.slots.map(slot=>`<div class="field-row"><label>${escapeHtml(slot.label)}</label>${dropdown(slot.id,slot.choices,slot.label)}</div>`).join('');
  } else if(t.type==='code_fill'){
    // Every blank uses a predefined option list; no code editing or execution.
    const slots=Object.fromEntries(c.slots.map(slot=>[slot.id,slot]));
    const lineHtml=c.lines.map(line=>{
      const prefix='<span class="code-indent" style="width:'+Number(line.indent)*17+'px"></span>';
      if (line.text !== undefined) return '<div class="code-line">'+prefix+escapeHtml(line.text)+'</div>';
      const slot=slots[line.slot];
      const answers=dropdown(slot.id,slot.choices,slot.label);
      return '<div class="code-line">'+prefix+escapeHtml(line.before||'')+answers+escapeHtml(line.after||'')+'</div>';
    }).join('');
    html='<p class="form-note">Choose each expression from a menu. Scroll the code sideways on a small screen.</p>'+
      '<div class="code-editor" role="region" tabindex="0" aria-label="Pseudocode blanks. Scroll horizontally if needed">'+lineHtml+'</div>';
  } else if (t.type==='numeric' || t.type==='state_prediction'){
    html=`<input class="number-input" id="numericValue" type="number" step="1" inputmode="numeric" placeholder="Enter an integer" aria-label="Numeric answer"/>`;
    if(t.type==='state_prediction')html+=`<p class="form-note">Predict the DP state before revealing its value in the table below.</p>`;
  } else if(t.type==='subset_selection'){
    html=`<div class="subset-grid">${c.items.map(item=>`
      <button class="subset-item ${state.selected.includes(item.id)?'active':''}" type="button" data-toggle-item="${escapeHtml(item.id)}" aria-pressed="${state.selected.includes(item.id)}">
        <strong>Item ${escapeHtml(item.id)}</strong><span>Weight ${item.weight}</span><span>Value ${item.value}</span>
      </button>`).join('')}</div>`;
    const sel=c.items.filter(x=>state.selected.includes(x.id));
    const w=sel.reduce((a,x)=>a+x.weight,0),v=sel.reduce((a,x)=>a+x.value,0);
    html+=`<div class="subset-stats"><div class="mini-stat ${w>c.capacity?'over':''}">Total weight<strong>${w} / ${c.capacity}</strong></div><div class="mini-stat">Total value<strong>${v}</strong></div></div>`;
    html+=`<p class="form-note">${w>c.capacity?'Over capacity — reconsider your selection.':'Select items to find a feasible optimal combination.'}</p>`;
  } else if(t.type==='path_pair'){
    html=`<p class="form-note">Small illustration: item weights [2,2,3], capacity 5. Select exactly two different paths.</p>`+opts(c.paths,'checkbox','pathpair');
  } else if(t.type==='sequence_order'){
    if(!state.order)state.order=c.blocks.map(x=>x.id).reverse();
    const lookup=Object.fromEntries(c.blocks.map(x=>[x.id,x]));
    html=`<p class="form-note">Use the arrows to reorder the blocks from first to last.</p>`+state.order.map((id,i)=>`
      <div class="sequence-block"><div><strong>${i+1}.</strong> ${escapeHtml(lookup[id].label)}</div>
      <div class="sequence-actions"><button class="move-btn" type="button" data-move="${i}" data-dir="-1" ${i===0?'disabled':''} aria-label="Move ${escapeHtml(id)} up">↑</button>
      <button class="move-btn" type="button" data-move="${i}" data-dir="1" ${i===state.order.length-1?'disabled':''} aria-label="Move ${escapeHtml(id)} down">↓</button></div></div>`).join('');
  } else if(t.type==='strategy_decision'){
    html=`<div class="mini-title">SELECT A STRATEGY</div><div class="strategy-group">${opts(c.strategies,'radio','strategy')}</div>
      <div class="mini-title">CHOOSE THE REASONS THAT SUPPORT IT</div><div class="strategy-group">${opts(c.reasons,'checkbox','reason')}</div>`;
  } else if(t.type==='reflection'){
    html=`<p class="form-note">Which skill would you like to revisit later? This reflection is not correctness-graded.</p>`
      +c.skills.map(x=>`<label class="option"><input type="radio" name="reflectSkill" value="${escapeHtml(x.id)}"/><span>${escapeHtml(x.label)}</span></label>`).join('')
      +`<label class="option"><input type="checkbox" name="acknowledged" value="yes"/><span>I reviewed my reasoning and want to finish this exercise.</span></label>`;
  }
  root.innerHTML=html;
  syncButtons();
}
// Convert each UI control into the typed JSON expected by the shared backend.
function getResponse(){
  const t=state.view?.current_task;
  if(!t)return null;
  const root=$('taskControls');
  const chosen=(name)=>Array.from(root.querySelectorAll(`input[name="${name}"]:checked`)).map(x=>x.value);
  switch(t.type){
    case 'single_choice':return chosen('answer').length?{type:t.type,option_id:chosen('answer')[0]}:null;
    case 'multiple_choice':return chosen('multichoice').length?{type:t.type,option_ids:chosen('multichoice')}:null;
    case 'classification':case 'matching':case 'algorithm_comparison':case 'formula_slots':case 'code_fill':{
      const maps=Array.from(root.querySelectorAll('select[data-map-key]'));
      if(!maps.length||maps.some(x=>!x.value))return null;
      return {type:t.type,assignments:Object.fromEntries(maps.map(x=>[x.dataset.mapKey,x.value]))};
    }
    case 'numeric':case 'state_prediction':{
      const input=root.querySelector('#numericValue');
      const v=input?.value?.trim();
      if(!v||!/^[-+]?\d+$/.test(v))return null;
      return {type:t.type,value:Number(v)};
    }
    case 'subset_selection':return {type:t.type,selected_item_ids:state.selected.slice()};
    case 'path_pair':return chosen('pathpair').length===2?{type:t.type,path_ids:chosen('pathpair')}:null;
    case 'sequence_order':return {type:t.type,block_ids:state.order?.slice()||[]};
    case 'strategy_decision':return chosen('strategy').length&&chosen('reason').length?{type:t.type,strategy_id:chosen('strategy')[0],reason_ids:chosen('reason')}:null;
    case 'reflection':return chosen('reflectSkill').length&&chosen('acknowledged').length?{type:t.type,selected_skill_code:chosen('reflectSkill')[0],acknowledged:true}:null;
    default:return null;
  }
}
function syncButtons(){
  $('submitBtn').disabled=state.pending||!getResponse()||Boolean(state.lastResult?.accepted);
}
$('taskControls').addEventListener('change',()=>{
  if(!state.lastResult?.accepted) {
    $('feedback').hidden=true;
    state.lastResult=null;
  }
  syncButtons();
});
$('taskControls').addEventListener('input',syncButtons);
$('taskControls').addEventListener('click',(event)=>{
  const item=event.target.closest('[data-toggle-item]');
  if(item){
    if(state.lastResult?.accepted)return;
    const id=item.dataset.toggleItem;
    state.selected=state.selected.includes(id)?state.selected.filter(x=>x!==id):[...state.selected,id];
    renderControls();
    $('feedback').hidden=true;
    return;
  }
  const move=event.target.closest('[data-move]');
  if(move){
    if(state.lastResult?.accepted)return;
    const from=Number(move.dataset.move),to=from+Number(move.dataset.dir);
    if(!state.order||to<0||to>=state.order.length)return;
    [state.order[from],state.order[to]]=[state.order[to],state.order[from]];
    renderControls();
    $('feedback').hidden=true;
  }
});
function renderFeedback(result){
  const feedback=$('feedback');
  feedback.hidden=false;
  feedback.className=`feedback ${result.outcome==='incorrect'?'incorrect':result.outcome==='valid_alternative'?'alternative':result.outcome==='acknowledged'?'acknowledged':''}`;
  const title=result.outcome==='incorrect'?'Not quite — think it through':result.outcome==='valid_alternative'?'Valid alternative':result.outcome==='acknowledged'?'Reflection recorded':result.outcome==='completed_with_support'?'Completed with support':'Well reasoned!';
  feedback.innerHTML=`<b>${escapeHtml(title)}</b><div>${escapeHtml(result.feedback?.message||'')}</div>`

    +(result.worked_solution?`<p><b>Worked answer:</b> ${escapeHtml(result.worked_solution)}</p>`:'')
    +(result.stage_completion_message && result.stage_completion_message!=='Checkpoint completed.'?`<p>${escapeHtml(result.stage_completion_message)}</p>`:'');
  if(result.accepted){
    $('submitBtn').hidden=true;
    $('continueBtn').hidden=false;
    $('continueBtn').textContent=result.attempt_status==='completed'?'View learning summary →':'Continue →';
    $('hintBtn').disabled=true;
    $('supportBtn').hidden=true;
  }
  syncButtons();
}
// Authoritative grading always happens on FastAPI, not inside this browser.
async function submit(){
  if(state.pending||state.lastResult?.accepted)return;
  const response=getResponse();
  if(!response){toast('Complete your answer first.');return}
  const v=state.view,t=v.current_task;
  const payload={client_submission_id:crypto.randomUUID(),stage_key:v.stage.stage_key,task_key:t.task_key,response};
  try{
    busy(true,'Checking your reasoning…');
    const result=await api(`/api/attempts/${v.attempt_id}/submissions`,{method:'POST',body:payload});
    state.lastResult=result;
    renderFeedback(result);
    if(result.accepted && v.stage.stage_key==='K04') await loadTrace();
  }catch(e){toast(e.message)}finally{busy(false);$('actionStatus').textContent=''}
}
function renderHints(){
  const s=state.view.stage;
  $('hintsList').innerHTML=s.hints.map(h=>`<div class="hint"><strong>HINT ${h.level}</strong>${escapeHtml(h.text)}</div>`).join('');
  $('hintBtn').disabled=state.pending||s.hints.length>=s.hint_count;
  $('hintBtn').textContent=s.hint_count===0?'No hints for this step':s.hints.length===s.hint_count?'All hints revealed':`Reveal hint ${s.hints.length+1} / ${s.hint_count}`;
  $('supportBtn').hidden=!s.can_complete_with_support||Boolean(state.lastResult?.accepted);
}
async function requestHint(){
  if(state.pending||state.lastResult?.accepted)return;
  try{
    busy(true);
    const result=await api(`/api/attempts/${state.view.attempt_id}/hints`,{method:'POST',body:{stage_key:state.view.stage.stage_key}});
    state.view.stage.hints=result.hints;
    state.view.stage.can_complete_with_support=result.can_complete_with_support;
    renderHints();
  }catch(e){toast(e.message)}finally{busy(false)}
}
async function support(){
  if(state.pending||state.lastResult?.accepted)return;
  const v=state.view;
  if(!confirm('Show the worked answer and advance? This task will be recorded as completed with support, not independently correct.'))return;
  const payload={client_submission_id:crypto.randomUUID(),stage_key:v.stage.stage_key,task_key:v.current_task.task_key};
  try{
    busy(true);
    const result=await api(`/api/attempts/${v.attempt_id}/support`,{method:'POST',body:payload});
    state.lastResult=result;
    renderFeedback(result);
  }catch(e){toast(e.message)}finally{busy(false)}
}
async function loadTrace(){
  if(!state.view||!state.view.trace_available)return;
  try{
    const trace=await api(`/api/attempts/${state.view.attempt_id}/trace`);
    state.trace=trace;
    renderTrace();
  }catch(e){if(e.status!==403)toast('Could not load trace: '+e.message)}
}
function renderTrace(){
  const trace=state.trace;
  if(!trace)return;
  const root=$('visualPanel');
  root.hidden=false;
  const header=`<h3>DP table</h3><p class="visual-sub">${trace.full_trace_unlocked?'Final table. Each cell is the best value for its row and capacity.':'The current and future answers remain hidden until you solve them.'}</p>`;
  let html=`<div class="dp-scroller"><table class="dp-table"><thead><tr><th>Items / c</th>${trace.table[0].map((_,c)=>`<th>${c}</th>`).join('')}</tr></thead><tbody>`;
  for(let i=0;i<trace.table.length;i++){
    html+=`<tr><th>${escapeHtml(trace.row_labels[i])}</th>`;
    for(let c=0;c<trace.table[i].length;c++){
      const val=trace.table[i][c];
      const active=trace.active?.row===i&&trace.active?.capacity===c;
      html+=`<td class="${val===null?'masked':i>0&&c>0?'revealed':''} ${active?'active':''}" title="dp[${i}][${c}]">${val===null?'—':val}</td>`;
    }
    html+='</tr>';
  }
  html+='</tbody></table></div>';
  root.innerHTML=header+html+`<p class="dp-footnote">dp[i][c] = best value using the first i items with capacity at most c.</p>`;
}
function renderComplete(){
  $('exerciseView').hidden=true;
  $('completeView').hidden=false;
  const p=state.view.progress;
  const pct=p.first_try_attempted?Math.round(p.first_try_correct/p.first_try_attempted*100):0;
  $('summaryStats').innerHTML=`<div class="summary-stat"><strong>${p.completed_tasks}/${p.total_tasks}</strong><span>TASKS COMPLETED</span></div>
    <div class="summary-stat"><strong>${pct}%</strong><span>FIRST-TRY ACCURACY*</span></div>
    <div class="summary-stat"><strong>${p.hints_unlocked}</strong><span>HINTS OPENED</span></div>`;
  const b=state.view.blueprint;
  $('blueprint').innerHTML=Object.entries(b).map(([key,value])=>`<div class="blueprint-row"><div class="blueprint-label">${escapeHtml(key.replaceAll('_',' ').toUpperCase())}</div><div class="blueprint-value">${escapeHtml(value)}</div></div>`).join('');
  const mistakes=p.common_mistakes;
  $('mistakeSummary').innerHTML=`<b>Learning reflection</b><div>${p.wrong_submissions} incorrect attempts · ${p.completed_with_support} tasks completed with support.</div>`
    +(mistakes.length?`<div style="margin-top:8px">Review any questions where you needed another try. The goal is to understand the method, not memorize answers.</div>`:'<div>You completed the activities without a recorded misconception.</div>')
    +`<div style="margin-top:9px;font-size:11px;color:#89978e">* First-try accuracy counts the first graded attempt for each task; ungraded reflection is excluded.</div>`;
}
async function restart(){
  if(state.session&&!confirm('Start a new EX001 attempt? This browser will stop resuming your current one.'))return;
  localStorage.removeItem(ATTEMPT_KEY);
  state.session=null;state.view=null;state.lastResult=null;
  await start();
}
$('startBtn').addEventListener('click',start);
$('submitBtn').addEventListener('click',submit);
$('continueBtn').addEventListener('click',refresh);
$('hintBtn').addEventListener('click',requestHint);
$('supportBtn').addEventListener('click',support);
$('restartTop').addEventListener('click',restart);
$('restartFinal').addEventListener('click',restart);

(async function bootstrap(){
  showWelcome();
  const stored=localStorage.getItem(ATTEMPT_KEY);
  if(stored){
    try{
      state.session=JSON.parse(stored);
      if(!state.session?.attempt_id||!state.session?.attempt_token)throw new Error('Session data is invalid');
      await refresh();
    }catch(e){localStorage.removeItem(ATTEMPT_KEY);state.session=null;showWelcome()}
  }
})();
