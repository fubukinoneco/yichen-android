import{A as oi,B as Sn,C as Tn,D as si,E as tt,F as ne,H as ci,I as ba,J as pe,K as Ft,L as Un,M as Yn,a as Ya,b as De,c as Ja,d as Qa,e as le,f as Za,g as Pe,i as Xa,j as Xe,k as nt,l as ke,m as ae,n as ni,o as ei,p as ti,t as et,u as ai,v as Ie,w as ii,x as ri,y as li,z as zt}from"./chunk-DCJRDWHM.js";import{a as _n,b as J}from"./chunk-TGWDRD4Z.js";import{b as E}from"./chunk-SQE76S5B.js";var ue=E(_n(),1),Oi=E(Ya(),1);function ye(n){let e=/^(\d{4})-(\d{2})-(\d{2})$/.exec(n);if(e===null)throw Object.assign(new Error("planning.date_invalid"),{code:"planning.date_invalid"});let t=Number(e[1]),r=Number(e[2]),a=Number(e[3]),l=new Date(0);if(l.setUTCHours(12,0,0,0),l.setUTCFullYear(t,r-1,a),!Number.isFinite(l.getTime())||l.getUTCFullYear()!==t||l.getUTCMonth()!==r-1||l.getUTCDate()!==a)throw Object.assign(new Error("planning.date_invalid"),{code:"planning.date_invalid"});return l}function ya(n){return`${String(n.getUTCFullYear()).padStart(4,"0")}-${String(n.getUTCMonth()+1).padStart(2,"0")}-${String(n.getUTCDate()).padStart(2,"0")}`}function ln(n,e){let t=ye(n);return t.setUTCDate(t.getUTCDate()+e),ya(t)}function di(n,e){return Math.round((ye(e).getTime()-ye(n).getTime())/864e5)}function ut(n,e){let t=ye(n);e==="month"&&t.setUTCDate(1);let r=e==="day"?0:(t.getUTCDay()+6)%7;t.setUTCDate(t.getUTCDate()-r);let a=ya(t),l=e==="day"?1:e==="week"?7:42;return{startDate:a,endDate:ln(a,l),dates:Array.from({length:l},(s,o)=>ln(a,o))}}function mt(n,e,t){if(e!=="month")return ln(n,t*(e==="week"?7:1));let r=ye(n),a=r.getUTCDate();r.setUTCDate(1),r.setUTCMonth(r.getUTCMonth()+t);let l=new Date(r);return l.setUTCMonth(l.getUTCMonth()+1,0),r.setUTCDate(Math.min(a,l.getUTCDate())),ya(r)}var Ur=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"long",day:"numeric",timeZone:"UTC"}),Kr=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"long",timeZone:"UTC"}),Wr=new Intl.DateTimeFormat("zh-CN",{weekday:"short",timeZone:"UTC"}),pi=new Intl.DateTimeFormat("zh-CN",{month:"numeric",day:"numeric",timeZone:"UTC"});function je(n){return Ur.format(ye(n))}var Hr=["\u521D\u4E00","\u521D\u4E8C","\u521D\u4E09","\u521D\u56DB","\u521D\u4E94","\u521D\u516D","\u521D\u4E03","\u521D\u516B","\u521D\u4E5D","\u521D\u5341","\u5341\u4E00","\u5341\u4E8C","\u5341\u4E09","\u5341\u56DB","\u5341\u4E94","\u5341\u516D","\u5341\u4E03","\u5341\u516B","\u5341\u4E5D","\u4E8C\u5341","\u5EFF\u4E00","\u5EFF\u4E8C","\u5EFF\u4E09","\u5EFF\u56DB","\u5EFF\u4E94","\u5EFF\u516D","\u5EFF\u4E03","\u5EFF\u516B","\u5EFF\u4E5D","\u4E09\u5341"];function Vr(n=(e,t)=>new Intl.DateTimeFormat(e,t)){try{let e=n("zh-CN",{calendar:"chinese",month:"long",day:"numeric",timeZone:"UTC"});return e.resolvedOptions().calendar!=="chinese"?()=>null:t=>{let r=e.formatToParts(ye(t)),a=r.find(s=>s.type==="month")?.value,l=r.find(s=>s.type==="day")?.value;return a===void 0||l===void 0?null:`${a}${Hr[Number(l)-1]??`${l}\u65E5`}`}}catch{return()=>null}}var Et=Vr();function gi(n,e){if(e==="month")return Kr.format(ye(n));if(e==="day")return je(n);let t=ut(n,e);return`${je(t.startDate)} - ${pi.format(ye(ln(t.endDate,-1)))}`}function Mt(n){let e=ye(n);return{weekday:Wr.format(e),date:pi.format(e),day:e.getUTCDate()}}function Kn(n){let e=new Intl.DateTimeFormat("en-CA",{timeZone:n,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});return t=>{if(!Number.isFinite(t))throw new Error("planning.time_invalid");let r=e.formatToParts(t),a=l=>r.find(s=>s.type===l)?.value??"";return{date:`${a("year").padStart(4,"0")}-${a("month")}-${a("day")}`,time:`${a("hour")}:${a("minute")}`}}}function At(){return Intl.DateTimeFormat().resolvedOptions().timeZone}var ha=Object.freeze([]),Ot=new WeakMap,at=new WeakSet;function ft(n){let e=Ot.get(n);return e===void 0&&(e={snapshot:ha,listeners:new Set,resolutionListeners:new Set},Ot.set(n,e)),e}function xa(n,e){n.snapshot=Object.freeze(e);for(let t of Array.from(n.listeners))if(n.listeners.has(t))try{t()}catch{}}function Be(n,e){if(at.has(n))return Object.freeze(e);let t=ft(n),r=t.snapshot.find(l=>l.mutationId===e.mutationId);if(r!==void 0&&r.action!==e.action)throw Object.assign(new Error("Planning mutation action changed"),{code:"planning.mutation_conflict"});let a=Object.freeze({...r,...e,status:e.status==="running"&&(r?.status==="uncertain"||r?.status==="resolving")?"resolving":e.status,send:r?.send??e.send});return xa(t,[...t.snapshot.filter(l=>l.mutationId!==e.mutationId),a]),a}function ze(n,e,t){if(at.has(n))return;let r=ft(n),a=r.snapshot.filter(s=>s.mutationId!==e);if(a.length===r.snapshot.length||(xa(r,a),t===void 0))return;let l=Object.freeze(t);for(let s of Array.from(r.resolutionListeners))if(r.resolutionListeners.has(s))try{s(l)}catch{}}function ui(n){at.add(n);let e=Ot.get(n);e!==void 0&&(xa(e,ha),e.listeners.clear(),e.resolutionListeners.clear(),Ot.delete(n))}function $t(n){return at.has(n)?ha:ft(n).snapshot}function mi(n,e){if(at.has(n))return()=>{};let t=ft(n);return t.listeners.add(e),()=>{t.listeners.delete(e)}}function Lt(n,e){if(at.has(n))return()=>{};let t=ft(n);return t.resolutionListeners.add(e),()=>{t.resolutionListeners.delete(e)}}function va(n){if(n===null||typeof n!="object")return{code:"planning.transport_failed",field:null,category:null};let e="code"in n&&typeof n.code=="string"?n.code:"planning.transport_failed",t="safeParams"in n?n.safeParams:null,r=t!==null&&typeof t=="object"&&"field"in t&&typeof t.field=="string"?t.field:null,a="category"in n&&typeof n.category=="string"?n.category:null;return{code:e,field:r,category:a}}var Yr=new Set(["planning.request_invalid","planning.item_not_found","planning.revision_conflict","planning.mutation_conflict","planning.item_kind_mismatch","planning.item_archived","planning.item_not_archived","planning.reference_not_found","planning.reference_archived","planning.state_conflict","planning.scope_denied","planning.scope_closed"]);function Pa(n){let e=va(n);return Yr.has(e.code)||["validation","authentication","authorization","not_found","conflict"].includes(e.category??"")}var Ln=class extends Error{constructor(t,r){super("Planning operation outcome has not been confirmed");this.mutationId=t;this.originalError=r;this.name="PlanningMutationUncertainError"}mutationId;originalError;code="planning.effect_uncertain"};async function _e(n,e,t,r){let a=Be(n,{mutationId:e,action:t,status:"running",send:r});try{let l=await a.send();if(l.receipt.mutation_id!==e||l.receipt.action!==t)throw new Error("Planning receipt does not match the submitted operation");return ze(n,e,{mutationId:e,status:"committed",receipt:l.receipt}),l.receipt}catch(l){if(Pa(l))throw ze(n,e,{mutationId:e,status:"rejected",error:l}),l;try{let s=await n.operationGet({mutation_id:e});if(s.receipt!==null&&s.receipt.mutation_id===e&&s.receipt.action===t)return ze(n,e,{mutationId:e,status:"committed",receipt:s.receipt}),s.receipt}catch{}throw Be(n,{...a,status:"uncertain"}),new Ln(e,l)}}function fi(n){return va(n).code==="planning.revision_conflict"}function tn(n){let{code:e,field:t,category:r}=va(n),a={"task_tree.maximum_items":"\u5B8C\u6574\u4EFB\u52A1\u6811\u8D85\u8FC7 5000 \u9879\uFF0C\u672A\u8FD4\u56DE\u6B8B\u7F3A\u4EFB\u52A1\u6811","range.maximum_days":"\u7B5B\u9009\u8303\u56F4\u8D85\u8FC7 3660 \u5929\uFF0C\u8BF7\u7F29\u5C0F\u65E5\u671F\u8303\u56F4","projection.maximum_record_groups":"\u6536\u652F\u7EDF\u8BA1\u5206\u7EC4\u8FC7\u591A\uFF0C\u8BF7\u7F29\u5C0F\u7B5B\u9009\u8303\u56F4","projection.maximum_budget_groups":"\u9884\u7B97\u7EDF\u8BA1\u5206\u7EC4\u8FC7\u591A\uFF0C\u8BF7\u7F29\u5C0F\u7B5B\u9009\u8303\u56F4"};return e==="planning.request_invalid"&&t!==null&&a[t]!==void 0?`${a[t]} [${e}]`:`${{"planning.request_invalid":"\u5185\u5BB9\u4E0D\u7B26\u5408\u8981\u6C42\uFF0C\u8BF7\u68C0\u67E5\u586B\u5199\u9879","planning.item_not_found":"\u8FD9\u6761\u8BB0\u5F55\u4E0D\u5B58\u5728\u6216\u5DF2\u4E0D\u53EF\u8BBF\u95EE","planning.revision_conflict":"\u8BB0\u5F55\u5DF2\u5728\u5176\u4ED6\u4F4D\u7F6E\u66F4\u65B0\uFF0C\u4F60\u7684\u8F93\u5165\u4ECD\u4FDD\u7559","planning.mutation_conflict":"\u8FD9\u6B21\u64CD\u4F5C\u7684\u5185\u5BB9\u4E0E\u5DF2\u63D0\u4EA4\u5185\u5BB9\u4E0D\u4E00\u81F4\uFF0C\u8BF7\u5148\u786E\u8BA4\u539F\u64CD\u4F5C\u7ED3\u679C","planning.item_kind_mismatch":"\u8BB0\u5F55\u7C7B\u578B\u4E0E\u64CD\u4F5C\u4E0D\u5339\u914D","planning.item_archived":"\u8BB0\u5F55\u5DF2\u5F52\u6863\uFF0C\u8BF7\u5148\u6062\u590D","planning.item_not_archived":"\u8BB0\u5F55\u5C1A\u672A\u5F52\u6863","planning.reference_not_found":"\u5173\u8054\u4EFB\u52A1\u4E0D\u5B58\u5728","planning.reference_archived":"\u5173\u8054\u4EFB\u52A1\u5DF2\u5F52\u6863","planning.state_conflict":"\u8BB0\u5F55\u72B6\u6001\u5DF2\u6539\u53D8\uFF0C\u8BF7\u67E5\u770B\u6700\u65B0\u5185\u5BB9","planning.cursor_expired":"\u5217\u8868\u5DF2\u53D1\u751F\u53D8\u5316\uFF0C\u8BF7\u5237\u65B0\u540E\u7EE7\u7EED","planning.storage_unavailable":"\u8BA1\u5212\u6570\u636E\u6682\u65F6\u4E0D\u53EF\u7528\uFF0C\u8BF7\u91CD\u8BD5","planning.storage_integrity":"\u8BA1\u5212\u6570\u636E\u6821\u9A8C\u5931\u8D25\uFF0C\u672A\u8986\u76D6\u4F60\u7684\u8F93\u5165","planning.effect_uncertain":"\u64CD\u4F5C\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\u3002\u8BF7\u67E5\u8BE2\u7ED3\u679C\uFF0C\u6216\u91CD\u8BD5\u540C\u4E00\u6B21\u64CD\u4F5C","planning.scope_denied":"\u5F53\u524D\u5DE5\u4F5C\u533A\u6CA1\u6709\u8BA1\u5212\u6A21\u5757\u8BBF\u95EE\u6743\u9650","planning.scope_closed":"\u5DE5\u4F5C\u533A\u5DF2\u5207\u6362\uFF0C\u672C\u6B21\u8BFB\u53D6\u5DF2\u505C\u6B62","planning.read_invalidated":"\u6570\u636E\u5DF2\u66F4\u65B0\uFF0C\u8BF7\u5237\u65B0","planning.date_invalid":"\u65E5\u671F\u65E0\u6548","planning.time_nonexistent":"\u8FD9\u4E2A\u5F53\u5730\u65F6\u95F4\u4E0D\u5B58\u5728\uFF0C\u8BF7\u9009\u62E9\u5176\u4ED6\u65F6\u95F4","planning.time_ambiguous":"\u8FD9\u4E2A\u5F53\u5730\u65F6\u95F4\u5BF9\u5E94\u4E24\u4E2A\u65F6\u523B\uFF0C\u8BF7\u9009\u62E9\u4E00\u4E2A","planning.duration_invalid":"\u7ED3\u675F\u65F6\u95F4\u5FC5\u987B\u665A\u4E8E\u5F00\u59CB\u65F6\u95F4","planning.title_required":"\u8BF7\u586B\u5199\u6807\u9898","planning.schedule_required":"\u8BF7\u5148\u5B89\u6392\u65F6\u95F4","planning.recurrence_dates_required":"\u8BF7\u9009\u62E9\u81F3\u5C11\u4E00\u4E2A\u91CD\u590D\u65E5\u671F","planning.finance_conversion_invalid":"\u8BF7\u586B\u5199\u6362\u7B97\u540E\u7684\u5E01\u79CD\u548C\u6709\u6548\u91D1\u989D"}[e]??(r==="authorization"?"\u5F53\u524D\u5DE5\u4F5C\u533A\u6CA1\u6709\u8BA1\u5212\u6A21\u5757\u8BBF\u95EE\u6743\u9650":r==="authentication"?"\u8BF7\u5148\u767B\u5F55":"\u64CD\u4F5C\u672A\u5B8C\u6210\uFF0C\u8BF7\u91CD\u8BD5")}${t===null?"":`\uFF08${t}\uFF09`} [${e}]`}function In(n){return Object.assign(new Error(n),{code:n})}var bt={archive:"active",direction:null,effective_currency:null,category:null,search:null,min_amount:null,max_amount:null};function ka(n){let[e,t]=n.split("-").map(Number);return new Date(Date.UTC(e,t,1)).toISOString().slice(0,10)}function yt(n,e){let t=n.slice(0,7);return{mode:e===void 0?"month":"custom",startMonth:t,endMonth:t,year:n.slice(0,4),startDate:e?.startDate??`${t}-01`,endDate:e?.endDate??ln(ka(t),-1)}}function ht(n,e,t){if(n.mode==="month"){let r=n.startMonth;return!/^\d{4}-(0[1-9]|1[0-2])$/.test(r)||Number(r.slice(0,4))<1e3||Number(r.slice(0,4))>9998?null:{start_date:`${r}-01`,end_date:ka(r),time_zone:t}}if(n.mode==="year")return!/^\d{4}$/.test(n.year)||Number(n.year)<1e3||Number(n.year)>9998?null:{start_date:`${n.year}-01-01`,end_date:`${Number(n.year)+1}-01-01`,time_zone:t};if(n.mode==="months")return![n.startMonth,n.endMonth].every(r=>/^\d{4}-(0[1-9]|1[0-2])$/.test(r)&&Number(r.slice(0,4))>=1e3&&Number(r.slice(0,4))<=9998)||n.startMonth>n.endMonth?null:{start_date:`${n.startMonth}-01`,end_date:ka(n.endMonth),time_zone:t};if(!/^\d{4}-\d{2}-\d{2}$/.test(n.startDate)||!/^\d{4}-\d{2}-\d{2}$/.test(n.endDate)||n.startDate>n.endDate)return null;try{return ln(n.startDate,0),{start_date:n.startDate,end_date:ln(n.endDate,1),time_zone:t}}catch{return null}}function bi(n){if(!/^\d{1,18}(?:\.\d{1,4})?$/.test(n))return null;let[e,t=""]=n.split(".");return BigInt(e)*10000n+BigInt(t.padEnd(4,"0"))}function yi(n,e){let t=n===""?null:bi(n),r=e===""?null:bi(e);return(n===""||t!==null)&&(e===""||r!==null)&&(t===null||r===null||t<=r)}var hi=28e3;function xi(n,e){return n.range.start_date===e.range.start_date&&n.range.end_date===e.range.end_date&&n.range.time_zone===e.range.time_zone&&n.archive===e.archive&&n.direction===e.direction&&n.effective_currency===e.effective_currency&&n.category===e.category&&n.search===e.search&&n.min_amount===e.min_amount&&n.max_amount===e.max_amount}var Ee=E(_n());var wa=Object.freeze([]),jt=new WeakMap,it=new WeakSet;function vt(n){let e=jt.get(n);return e===void 0&&(e={snapshot:wa,listeners:new Set,results:new Set},jt.set(n,e)),e}function Ra(n,e){n.snapshot=Object.freeze(e);for(let t of Array.from(n.listeners))if(n.listeners.has(t))try{t()}catch{}}function xt(n,e,t){if(it.has(n))return{...e,status:t};let r=vt(n),a=r.snapshot.find(s=>s.mutationId===e.mutationId);if(a!==void 0&&a.operation!==e.operation)throw Object.assign(new Error("Planning operation changed"),{code:"planning.mutation_conflict"});let l=Object.freeze({...a??e,status:t==="running"&&a!==void 0?"resolving":t});return Ra(r,[...r.snapshot.filter(s=>s.mutationId!==l.mutationId),l]),l}function qt(n,e){if(it.has(n))return;let t=vt(n),r=t.snapshot.filter(a=>a.mutationId!==e.mutationId);if(r.length!==t.snapshot.length){Ra(t,r);for(let a of Array.from(t.results))if(t.results.has(a))try{a(e)}catch{}}}function _a(n,e){return e!==null&&e.mutation_id===n.mutationId&&(e.operation??e.action)===n.operation}async function Pt(n,e){let t=xt(n,e,"running");try{let r=await t.send();if(!_a(t,r.receipt))throw new Error("Planning receipt did not match the submitted operation");return qt(n,{mutationId:t.mutationId,status:"committed",receipt:r.receipt}),r.receipt}catch(r){if(Pa(r))throw qt(n,{mutationId:t.mutationId,status:"rejected",error:r}),r;try{let a=await t.lookup();if(_a(t,a.receipt))return qt(n,{mutationId:t.mutationId,status:"committed",receipt:a.receipt}),a.receipt}catch{}throw xt(n,t,"uncertain"),new Ln(t.mutationId,r)}}async function vi(n,e){let t=xt(n,e,"resolving");try{let r=await t.lookup();return _a(t,r.receipt)?(qt(n,{mutationId:t.mutationId,status:"committed",receipt:r.receipt}),r.receipt):(xt(n,t,"uncertain"),null)}catch(r){throw xt(n,t,"uncertain"),new Ln(t.mutationId,r)}}function Ca(n){return it.has(n)?wa:vt(n).snapshot}function Pi(n,e){if(it.has(n))return()=>{};let t=vt(n);return t.listeners.add(e),()=>t.listeners.delete(e)}function ki(n,e){if(it.has(n))return()=>{};let t=vt(n);return t.results.add(e),()=>t.results.delete(e)}function _i(n){it.add(n);let e=jt.get(n);e!==void 0&&(Ra(e,wa),e.listeners.clear(),e.results.clear(),jt.delete(n))}var hn=Fe({inspect:{tauri:"planning_inspect",protocol:"planning.inspect"},calendarList:{tauri:"planning_calendar_list",protocol:"planning.calendar.list"},itemsList:{tauri:"planning_items_list",protocol:"planning.items.list"},get:{tauri:"planning_item_get",protocol:"planning.item.get"},taskTreeGet:{tauri:"planning_task_tree_get",protocol:"planning.task.tree.get"},itemDelete:{tauri:"planning_item_delete",protocol:"planning.item.delete"},operationGet:{tauri:"planning_operation_get",protocol:"planning.operation.get"},resolveLocalTime:{tauri:"planning_local_time_resolve",protocol:"planning.local_time.resolve"},eventCreate:{tauri:"planning_event_create",protocol:"planning.event.create"},eventUpdate:{tauri:"planning_event_update",protocol:"planning.event.update"},taskCreate:{tauri:"planning_task_create",protocol:"planning.task.create"},taskUpdate:{tauri:"planning_task_update",protocol:"planning.task.update"},taskComplete:{tauri:"planning_task_complete",protocol:"planning.task.complete"},archive:{tauri:"planning_archive",protocol:"planning.archive"},restore:{tauri:"planning_restore",protocol:"planning.restore"},recurrenceList:{tauri:"planning_recurrence_list",protocol:"planning.recurrence.list"},recurrencePreview:{tauri:"planning_recurrence_preview",protocol:"planning.recurrence.preview"},recurrenceSet:{tauri:"planning_recurrence_set",protocol:"planning.recurrence.set"},recurrenceState:{tauri:"planning_recurrence_state",protocol:"planning.recurrence.state"},occurrenceChange:{tauri:"planning_occurrence_change",protocol:"planning.occurrence.change"},scheduleOperationGet:{tauri:"planning_schedule_operation_get",protocol:"planning.schedule.operation.get"},financeSettingsGet:{tauri:"planning_finance_settings_get",protocol:"planning.finance.settings.get"},financeSettingsUpdate:{tauri:"planning_finance_settings_update",protocol:"planning.finance.settings.update"},financeRecordCreate:{tauri:"planning_finance_record_create",protocol:"planning.finance.record.create"},financeRecordUpdate:{tauri:"planning_finance_record_update",protocol:"planning.finance.record.update"},financeRecordsList:{tauri:"planning_finance_records_list",protocol:"planning.finance.records.list"},financeGet:{tauri:"planning_finance_get",protocol:"planning.finance.get"},financeArchive:{tauri:"planning_finance_archive",protocol:"planning.finance.archive"},financeRestore:{tauri:"planning_finance_restore",protocol:"planning.finance.restore"},financeBudgetCreate:{tauri:"planning_finance_budget_create",protocol:"planning.finance.budget.create"},financeBudgetUpdate:{tauri:"planning_finance_budget_update",protocol:"planning.finance.budget.update"},financeBudgetsList:{tauri:"planning_finance_budgets_list",protocol:"planning.finance.budgets.list"},financeProjection:{tauri:"planning_finance_projection",protocol:"planning.finance.projection"},financeCategories:{tauri:"planning_finance_categories",protocol:"planning.finance.categories"},financeStatistics:{tauri:"planning_finance_statistics",protocol:"planning.finance.statistics"},financeOperationGet:{tauri:"planning_finance_operation_get",protocol:"planning.finance.operation.get"}}),Na=class extends Error{code="planning.read_invalidated";constructor(){super("Planning read was superseded by a newer revision"),this.name="PlanningReadInvalidatedError"}},Bt=class extends Error{code="planning.scope_closed";constructor(){super("Planning runtime scope has closed"),this.name="PlanningScopeClosedError"}};function Fe(n){if(n!==null&&typeof n=="object"){for(let e of Object.values(n))Fe(e);Object.freeze(n)}return n}function Sa(n){let e=!1,t=0,r=0,a=0,l=0,s,o=new Set,i=new Map,p=()=>{if(e)throw new Bt},d=c=>{if(e||!Number.isSafeInteger(c)||c<=r)return;t=Math.max(t,c),r=c,a+=1;let y=Object.freeze({scopeKey:n.scopeKey,changeCursor:c});for(let f of Array.from(o))if(o.has(f))try{f(y)}catch{}},g=(c,y)=>{if(e)return Promise.reject(new Bt);let f=`${a}:${c.protocol}:${JSON.stringify(y)}`,_=i.get(f);if(_!==void 0)return _;let j=(async()=>{let u=await n.invoke(c.tauri,c.protocol,y);if(p(),u.change_cursor<t&&(u=await n.invoke(c.tauri,c.protocol,y),p(),u.change_cursor<t))throw new Na;return t=Math.max(t,u.change_cursor),Fe(u)})();return i.set(f,j),j.then(()=>{i.get(f)===j&&i.delete(f)},()=>{i.get(f)===j&&i.delete(f)}),j},b=async(c,y)=>{p();let f=await n.invoke(c.tauri,c.protocol,y),_=Fe(f);return d(f.receipt.change_cursor),_},m=async(c,y)=>{p();let f=await n.invoke(c.tauri,c.protocol,y);return p(),Fe(f)},N=async(c,y)=>{p();let f=await n.invoke(c.tauri,c.protocol,y);return d(f.receipt.change_cursor),Fe(f)},v={scopeKey:n.scopeKey,preferenceScope:n.preferenceScope??n.scopeKey,inspect:c=>g(hn.inspect,c),calendarList:c=>g(hn.calendarList,c),itemsList:c=>g(hn.itemsList,c),get:c=>g(hn.get,c),taskTreeGet:c=>g(hn.taskTreeGet,c),itemDelete:c=>b(hn.itemDelete,c),operationGet:async c=>{p();let y=await n.invoke(hn.operationGet.tauri,hn.operationGet.protocol,c);return p(),y.receipt!==null&&d(y.receipt.change_cursor),Fe(y)},resolveLocalTime:async c=>{p();let y=await n.invoke(hn.resolveLocalTime.tauri,hn.resolveLocalTime.protocol,c);return p(),Fe(y)},eventCreate:c=>b(hn.eventCreate,c),eventUpdate:c=>b(hn.eventUpdate,c),taskCreate:c=>b(hn.taskCreate,c),taskUpdate:c=>b(hn.taskUpdate,c),taskComplete:c=>b(hn.taskComplete,c),archive:c=>b(hn.archive,c),restore:c=>b(hn.restore,c),recurrenceList:c=>g(hn.recurrenceList,c),recurrencePreview:c=>m(hn.recurrencePreview,c),recurrenceSet:c=>N(hn.recurrenceSet,c),recurrenceState:c=>N(hn.recurrenceState,c),occurrenceChange:c=>N(hn.occurrenceChange,c),scheduleOperationGet:async c=>{let y=await m(hn.scheduleOperationGet,c);return y.receipt!==null&&d(y.receipt.change_cursor),y},financeSettingsGet:c=>g(hn.financeSettingsGet,c),financeSettingsUpdate:c=>N(hn.financeSettingsUpdate,c),financeRecordCreate:c=>N(hn.financeRecordCreate,c),financeRecordUpdate:c=>N(hn.financeRecordUpdate,c),financeRecordsList:c=>g(hn.financeRecordsList,c),financeGet:c=>g(hn.financeGet,c),financeArchive:c=>N(hn.financeArchive,c),financeRestore:c=>N(hn.financeRestore,c),financeBudgetCreate:c=>N(hn.financeBudgetCreate,c),financeBudgetUpdate:c=>N(hn.financeBudgetUpdate,c),financeBudgetsList:c=>g(hn.financeBudgetsList,c),financeProjection:c=>g(hn.financeProjection,c),financeCategories:c=>g(hn.financeCategories,c),financeStatistics:c=>g(hn.financeStatistics,c),financeOperationGet:async c=>{let y=await m(hn.financeOperationGet,c);return y.receipt!==null&&d(y.receipt.change_cursor),y},subscribeChanged:c=>{if(p(),o.add(c),o.size===1&&n.subscribeChanged!==void 0){let f=++l;try{s=n.subscribeChanged(_=>{f===l&&o.size>0&&_.scopeKey===n.scopeKey&&d(_.changeCursor)})}catch{}}let y=!0;return()=>{if(y&&(y=!1,o.delete(c),o.size===0)){l+=1;try{s?.()}catch{}s=void 0}}},dispose:()=>{if(!e){e=!0,l+=1,o.clear(),i.clear();try{s?.()}catch{}s=void 0,ui(v),_i(v)}}};return v}function he(n){return{target_type:"planning.item",target_id:n.item_id,expected_revision:n.revision}}function Cn(){return`planning-${globalThis.crypto.randomUUID()}`}var wi=E(_n());var ie=E(J()),kt=["CNY","USD","HKD","EUR","JPY","GBP","TWD","KRW","AUD","CAD","SGD","BHD","KWD"];function Ge({value:n,onChange:e,label:t="\u5E01\u79CD",disabled:r=!1}){let a=(0,wi.useId)();return(0,ie.jsxs)("label",{className:"planning-field",children:[t,(0,ie.jsx)("input",{"aria-label":t,list:a,value:n,required:!0,maxLength:3,autoComplete:"off",disabled:r,onChange:l=>e(l.currentTarget.value.toUpperCase())}),(0,ie.jsx)("datalist",{id:a,children:kt.map(l=>(0,ie.jsx)("option",{value:l},l))})]})}function Ta(n){return`${n.currency} ${n.amount}`}function Ri(n,e,t){return{target_type:`planning.finance.${n}`,target_id:e,expected_revision:t}}function Ci(n,e,t){if(!n)return null;if(!/^[A-Z]{3}$/.test(e)||!/^\d+(?:\.\d{1,4})?$/.test(t)||!/[1-9]/.test(t))throw In("planning.finance_conversion_invalid");return{currency:e,amount:t}}function Ni({enabled:n,currency:e,amount:t,onEnabled:r,onCurrency:a,onAmount:l,disabled:s=!1}){return(0,ie.jsxs)("fieldset",{className:"planning-fields planning-conversion",disabled:s,children:[(0,ie.jsxs)("label",{className:"planning-check-field",children:[(0,ie.jsx)("input",{type:"checkbox",checked:n,onChange:o=>r(o.currentTarget.checked)}),"\u624B\u52A8\u6362\u7B97"]}),n?(0,ie.jsxs)("div",{className:"planning-field-grid",children:[(0,ie.jsx)(Ge,{label:"\u6362\u7B97\u540E\u5E01\u79CD",value:e,onChange:a}),(0,ie.jsxs)("label",{className:"planning-field",children:["\u6362\u7B97\u540E\u91D1\u989D",(0,ie.jsx)("input",{"aria-label":"\u6362\u7B97\u540E\u91D1\u989D",inputMode:"decimal",required:!0,pattern:"[0-9]+(\\.[0-9]{1,4})?",value:t,onChange:o=>l(o.currentTarget.value)})]})]}):null]})}var ge=E(_n());function mn(n,e,t,r=!0,a=!0){let[l,s]=(0,ge.useState)(null),[o,i]=(0,ge.useState)(0),p=(0,ge.useRef)(t);p.current=t;let d=(0,ge.useRef)(0),g=(0,ge.useCallback)(()=>i(m=>m+1),[]);(0,ge.useEffect)(()=>{if(!r||!a)return;let m=!0,N=!1,v=n.subscribeChanged(()=>{d.current+=1,!N&&(N=!0,queueMicrotask(()=>{N=!1,m&&g()}))});return()=>{m=!1,d.current+=1,v()}},[r,a,g,n]),(0,ge.useEffect)(()=>{if(!r)return;let m=!0,N=++d.current;return s(v=>({runtime:n,key:e,data:v?.runtime===n&&v.key===e?v.data:null,error:null,pending:!0,refreshIndex:o})),p.current().then(v=>{m&&N===d.current&&s({runtime:n,key:e,data:v,error:null,pending:!1,refreshIndex:o})},v=>{m&&N===d.current&&s(c=>({runtime:n,key:e,data:c?.runtime===n&&c.key===e?c.data:null,error:v,pending:!1,refreshIndex:o}))}),()=>{m=!1}},[r,e,o,n]);let b=l?.runtime===n&&l.key===e?l:null;return{data:r?b?.data??null:null,error:r?b?.error??null:null,pending:r&&(b?.refreshIndex!==o||b.pending),refresh:g}}function Ti(n,e,t){let r=!1,a=()=>{if(r)throw Object.assign(new Error("Planning scope closed"),{code:"planning.scope_closed"})},l=(o,i)=>{if(o!==null){if(o.mutation_id!==i||o.action!=="category_save"||!Number.isSafeInteger(o.change_cursor)||!/^#[0-9A-F]{6}$/i.test(o.category?.color??""))throw new Error("Planning category receipt mismatch");r||t({scopeKey:n.scopeKey,changeCursor:o.change_cursor})}},s=n.dispose;return Object.assign(n,{async budgetDefaultsGet(o){a();let i=await e("planning.finance.budget.defaults.get",o);if(a(),i.defaults?.currency!==o.currency)throw new Error("Budget defaults currency mismatch");return i},async budgetDefaultsSave(o){a();let i=await e("planning.finance.budget.defaults.save",o);a();let p=i.receipt;if(p?.mutation_id!==o.mutation_id||p.action!=="budget_defaults_save"||p.defaults?.currency!==o.currency||p.defaults.revision!==o.expected_revision+1||!Number.isSafeInteger(p.change_cursor))throw new Error("Budget defaults receipt mismatch");return t({scopeKey:n.scopeKey,changeCursor:p.change_cursor}),i},async budgetDefaultsOperationGet(o){a();let i=await e("planning.finance.budget.defaults.operation.get",o);if(a(),i.receipt!==null){if(i.receipt.mutation_id!==o.mutation_id||i.receipt.action!=="budget_defaults_save"||!Number.isSafeInteger(i.receipt.change_cursor))throw new Error("Budget defaults receipt mismatch");t({scopeKey:n.scopeKey,changeCursor:i.receipt.change_cursor})}return i},async mobileFinanceProjection(o){a();let i=await n.financeProjection(o);return a(),i},async mobileFinanceCategories(o){a();let i=await n.financeCategories(o);return a(),i},async financeCategorySave(o){a();let i=await e("planning.finance.category.save",o);if(i.receipt?.category?.title!==o.title||i.receipt.category.revision!==o.expected_revision+1)throw new Error("Planning category receipt mismatch");return l(i.receipt,o.mutation_id),i},async financeCategoryOperationGet(o){a();let i=await e("planning.finance.category.operation.get",o);return l(i.receipt,o.mutation_id),i},dispose(){r||(r=!0,s())}})}function we(n){if(!("mobileFinanceProjection"in n)||typeof n.mobileFinanceProjection!="function"||!("mobileFinanceCategories"in n)||typeof n.mobileFinanceCategories!="function")throw Object.assign(new Error("Finance projection unavailable"),{code:"planning.storage_unavailable"});return n}async function Gt(n){let e=[],t=new Set,r=new Set,a=null,l=null;for(let s=0;s<100;s+=1){let o=await we(n).mobileFinanceCategories({search:null,limit:100,cursor:a});if(!Number.isSafeInteger(o.change_cursor)||l!==null&&l!==o.change_cursor)throw Object.assign(new Error("Category snapshot changed"),{code:"planning.cursor_expired"});if(l=o.change_cursor,o.categories.length>100||o.categories.length!==o.category_metadata.length)throw new Error("Invalid category page");for(let p=0;p<o.categories.length;p+=1){let d=o.category_metadata[p];if(d.title!==o.categories[p]||t.has(d.title))throw new Error("Invalid category page");t.add(d.title),e.push(d)}if(!o.has_more){if(o.next_cursor!=null)throw new Error("Invalid category cursor");return e}let i=o.next_cursor;if(!i||r.has(i)||o.categories.length===0)throw new Error("Incomplete category options");r.add(i),a=i}throw new Error("Category option limit exceeded")}var Si=["#347F89","#A76780","#6C8650","#A67744","#657EB4","#966EB0","#488C78","#B46458"];function Da(n){return n.trim()!==""&&new TextEncoder().encode(n).byteLength<=128&&!/[\u0000-\u001f\u007f-\u009f]/.test(n)}function Re(n,e){if(n===null)return"#7B868C";let t=e.find(a=>a.title===n)?.color;if(t!==void 0&&/^#[0-9a-f]{6}$/i.test(t))return t;let r=0;for(let a of n??"")r=(r<<5)-r+a.codePointAt(0)|0;return Si[(r>>>0)%Si.length]}var Ce=E(J());function xe({runtime:n,value:e,onChange:t,label:r="\u5206\u7C7B",disabled:a=!1,emptyLabel:l="\u672A\u5206\u7C7B"}){let s=mn(n,"finance:category-options",()=>Gt(n));return(0,Ce.jsxs)("label",{className:"planning-field planning-category-field",children:[r,(0,Ce.jsxs)("select",{"aria-label":r,value:e,disabled:a||s.pending||s.error!==null,"aria-busy":s.pending,onChange:o=>t(o.currentTarget.value),children:[(0,Ce.jsx)("option",{value:"",children:s.pending?"\u6B63\u5728\u8BFB\u53D6\u5206\u7C7B":l}),e!==""&&!s.data?.some(o=>o.title===e)?(0,Ce.jsx)("option",{value:e,children:e}):null,s.data?.map(o=>(0,Ce.jsx)("option",{value:o.title,children:o.title},o.title))]}),s.error!==null?(0,Ce.jsxs)("span",{className:"planning-load-status",role:"status",children:["\u672A\u80FD\u8BFB\u53D6\u5206\u7C7B\u3002",(0,Ce.jsx)("button",{type:"button",className:"planning-text-button",onClick:s.refresh,children:"\u91CD\u8BD5"})]}):null]})}var re=E(_n());var qn=E(J());function Mn(n){let[e,t]=(0,re.useState)(!1),[r,a]=(0,re.useState)(null),l=(0,re.useRef)(null),s=(0,re.useRef)(void 0),o=(0,re.useRef)(!0),i=(0,re.useRef)(!1);(0,re.useEffect)(()=>(o.current=!0,()=>{o.current=!1}),[]),(0,re.useEffect)(()=>ki(n,b=>{!o.current||i.current||l.current?.mutationId!==b.mutationId||(l.current=null,b.status==="committed"?(a(null),s.current?.(b.receipt)):a(b.error))}),[n]);let p=async(b,m)=>{if(!(i.current||r instanceof Ln)){i.current=!0,l.current=b,s.current=m,t(!0),a(null);try{let N=await Pt(n,b);o.current&&(l.current=null,a(null),m?.(N))}catch(N){o.current&&(a(N),N instanceof Ln||(l.current=null))}finally{i.current=!1,o.current&&t(!1)}}},d=async(b,m)=>{let N=m??l.current;if(!(N===null||i.current)){i.current=!0,l.current=N,t(!0);try{let v=b?await Pt(n,N):await vi(n,N);o.current&&v!==null?(l.current=null,a(null),s.current?.(v)):o.current&&a(new Ln(N.mutationId,new Error("Planning receipt is not available")))}catch(v){o.current&&a(v)}finally{i.current=!1,o.current&&t(!1)}}},g=r instanceof Ln;return{busy:e,error:r,uncertain:g,frozen:e||g,execute:p,lookup:()=>d(!1),lookupSubmission:b=>d(!1,b),retry:()=>d(!0),clearError:()=>{!i.current&&!g&&a(null)}}}function An({state:n}){return n.error===null?null:(0,qn.jsxs)("div",{className:"planning-resource-feedback",children:[(0,qn.jsx)("p",{className:"planning-error",role:"alert",children:tn(n.error)}),n.uncertain?(0,qn.jsxs)("div",{className:"planning-actions",children:[(0,qn.jsxs)("button",{type:"button",className:"planning-button",disabled:n.busy,onClick:()=>{n.lookup()},children:[(0,qn.jsx)(Tn,{size:15,"aria-hidden":"true"}),"\u67E5\u8BE2\u7ED3\u679C"]}),(0,qn.jsx)("button",{type:"button",className:"planning-button",disabled:n.busy,onClick:()=>{n.retry()},children:"\u91CD\u8BD5\u540C\u6B21\u64CD\u4F5C"})]}):null]})}function Ut({runtime:n}){let e=(0,re.useSyncExternalStore)(t=>Pi(n,t),()=>Ca(n),()=>Ca(n));return e.every(t=>t.status==="running")?null:(0,qn.jsxs)("section",{className:"planning-pending-operations","aria-label":"\u5F85\u786E\u8BA4\u64CD\u4F5C",children:[(0,qn.jsx)("h3",{children:"\u5F85\u786E\u8BA4\u64CD\u4F5C"}),e.filter(t=>t.status!=="running").map(t=>(0,qn.jsx)(Jr,{runtime:n,operation:t},t.mutationId))]})}function Jr({runtime:n,operation:e}){let t=Mn(n),r=t.busy||e.status!=="uncertain";return(0,qn.jsxs)("div",{className:"planning-pending-operation",children:[(0,qn.jsx)("strong",{children:e.label}),(0,qn.jsx)("code",{children:e.mutationId}),(0,qn.jsxs)("div",{className:"planning-actions",children:[(0,qn.jsx)("button",{type:"button",className:"planning-text-button",disabled:r,onClick:()=>{t.uncertain?t.retry():t.execute(e)},children:"\u91CD\u8BD5\u540C\u6B21\u64CD\u4F5C"}),(0,qn.jsx)("button",{type:"button",className:"planning-text-button",disabled:r,onClick:()=>{t.lookupSubmission(e)},children:"\u67E5\u8BE2\u7ED3\u679C"})]}),t.error!==null?(0,qn.jsx)("p",{className:"planning-error",role:"alert",children:tn(t.error)}):null]})}var zn=E(J());function Di({runtime:n,timeZone:e,onOpen:t}){let[r,a]=(0,Ee.useState)(!1),[l,s]=(0,Ee.useState)(""),[o,i]=(0,Ee.useState)(""),[p,d]=(0,Ee.useState)(""),[g,b]=(0,Ee.useState)(null),[m,N]=(0,Ee.useState)(!1),[v,c]=(0,Ee.useState)(!1),y=mn(n,"finance:settings",()=>n.financeSettingsGet({}),r),f=Mn(n),_=g??y.data?.settings.default_currency??"",j=()=>t({finance:{kind:"record",amount:l,currency:_,direction:m?"income":"expense",title:o,category:p}}),u=async R=>{if(R.preventDefault(),f.frozen||y.data===null)return;let S={mutation_id:Cn(),amount:l,currency:_,time_zone:e,date:null,direction:m?"income":"expense",title:o.trim(),notes:"",category:p.trim()||null,manual_conversion:null};await f.execute({mutationId:S.mutation_id,operation:"record_create",label:"\u5FEB\u901F\u8BB0\u8D26",send:()=>n.financeRecordCreate(S),lookup:()=>n.financeOperationGet({mutation_id:S.mutation_id})},()=>{s(""),i(""),d(""),b(null)})};return(0,zn.jsxs)("details",{className:"planning-sidebar-finance-capture",open:r,onToggle:R=>a(R.currentTarget.open),children:[(0,zn.jsxs)("summary",{children:[(0,zn.jsx)(ei,{size:14}),"\u8BB0\u4E00\u7B14"]}),(0,zn.jsxs)("form",{onSubmit:R=>{u(R)},children:[(0,zn.jsxs)("div",{className:"planning-quick-capture",children:[(0,zn.jsx)("input",{"aria-label":"\u5FEB\u901F\u8BB0\u8D26\u91D1\u989D",inputMode:"decimal",required:!0,pattern:"[0-9]+(\\.[0-9]{1,4})?",placeholder:"\u91D1\u989D",value:l,disabled:f.frozen,onChange:R=>s(R.currentTarget.value)}),(0,zn.jsx)("span",{className:"planning-quick-currency",children:_}),(0,zn.jsx)("button",{type:"submit",className:"planning-icon-button","aria-label":"\u4FDD\u5B58\u5FEB\u901F\u8BB0\u8D26",title:"\u4FDD\u5B58\u5FEB\u901F\u8BB0\u8D26",disabled:f.frozen||y.data===null||l==="",children:(0,zn.jsx)(Sn,{size:16})})]}),(0,zn.jsxs)("label",{className:"planning-field",children:["\u6807\u9898",(0,zn.jsx)("input",{"aria-label":"\u5FEB\u901F\u8BB0\u8D26\u6807\u9898",maxLength:1024,value:o,disabled:f.frozen,onChange:R=>i(R.currentTarget.value)})]}),(0,zn.jsx)(xe,{runtime:n,label:"\u5FEB\u901F\u8BB0\u8D26\u5206\u7C7B",value:p,disabled:f.frozen,onChange:d}),(0,zn.jsxs)("div",{className:"planning-sidebar-capture-options",children:[(0,zn.jsxs)("label",{children:[(0,zn.jsx)("input",{type:"checkbox",checked:m,disabled:f.frozen,onChange:R=>N(R.currentTarget.checked)}),"\u6536\u5165"]}),(0,zn.jsx)("button",{type:"button",className:"planning-text-button",disabled:f.frozen,onClick:()=>c(R=>!R),children:"\u5E01\u79CD"}),(0,zn.jsx)("button",{type:"button",className:"planning-text-button",disabled:f.frozen,onClick:j,children:"\u8BE6\u60C5"})]}),v?(0,zn.jsx)(Ge,{value:_,disabled:f.frozen,onChange:b}):null]}),y.error!==null?(0,zn.jsx)("p",{className:"planning-error",role:"alert",children:tn(y.error)}):null,(0,zn.jsx)(An,{state:f})]})}var fn=E(J());function Kt(n){if(!/^\d+(?:\.\d{1,4})?$/.test(n))return 0n;let[e,t=""]=n.split(".");return BigInt(e??"0")*10000n+BigInt(t.padEnd(4,"0"))}function Ue(n,e){let t=Kt(n),r=Kt(e);if(r===0n)return t>0n?100:0;let a=t*10000n/r;return Number(a>10000n?10000n:a)/100}function Ii({runtime:n,today:e,timeZone:t,refreshIndex:r,onOpen:a}){let l=`${e.slice(0,7)}-01`,s=mn(n,`sidebar:finance:${l}:${r}`,()=>n.financeStatistics({...bt,range:{start_date:l,end_date:mt(l,"month",1),time_zone:t},category:null})),o=mn(n,`sidebar:budgets:${e}:${r}`,()=>n.financeBudgetsList({...bt,range:{start_date:e,end_date:ln(e,1),time_zone:t},page:{cursor:null,limit:6},archive:"active"}));return(0,fn.jsxs)("section",{className:"planning-sidebar-section","aria-label":"\u9884\u7B97",children:[(0,fn.jsxs)("header",{className:"planning-sidebar-section-heading",children:[(0,fn.jsxs)("h3",{children:[(0,fn.jsx)(Ft,{size:15,"aria-hidden":"true"}),"\u9884\u7B97"]}),(0,fn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u6253\u5F00\u6536\u652F\u4E0E\u9884\u7B97","aria-label":"\u6253\u5F00\u6536\u652F\u4E0E\u9884\u7B97",onClick:()=>a({view:"finance",financeSection:"budgets"}),children:(0,fn.jsx)(le,{size:15})})]}),(0,fn.jsxs)("div",{className:"planning-sidebar-money-heading",children:[e.slice(0,7)," \u6536\u652F"]}),s.data?.totals.map(i=>{let p=Kt(i.income)>=Kt(i.expense)?i.income:i.expense;return(0,fn.jsxs)("button",{type:"button",className:"planning-sidebar-tile planning-sidebar-money",onClick:()=>a({view:"finance",financeSection:"records"}),children:[(0,fn.jsxs)("span",{className:"planning-sidebar-tile-heading",children:[(0,fn.jsx)("strong",{children:i.currency}),(0,fn.jsxs)("small",{children:["\u51C0\u6536\u652F ",i.net]})]}),(0,fn.jsxs)("span",{className:"planning-sidebar-money-row is-income",children:[(0,fn.jsxs)("span",{children:[(0,fn.jsx)(Ja,{size:12}),"\u6536\u5165"]}),(0,fn.jsx)("b",{children:i.income})]}),(0,fn.jsx)("span",{className:"planning-sidebar-money-bar is-income","aria-hidden":"true",children:(0,fn.jsx)("i",{style:{width:`${Ue(i.income,p)}%`}})}),(0,fn.jsxs)("span",{className:"planning-sidebar-money-row is-expense",children:[(0,fn.jsxs)("span",{children:[(0,fn.jsx)(le,{size:12}),"\u652F\u51FA"]}),(0,fn.jsx)("b",{children:i.expense})]}),(0,fn.jsx)("span",{className:"planning-sidebar-money-bar is-expense","aria-hidden":"true",children:(0,fn.jsx)("i",{style:{width:`${Ue(i.expense,p)}%`}})})]},i.currency)}),s.data!==null&&s.data.totals.length===0?(0,fn.jsx)("p",{className:"planning-muted",children:"\u672C\u6708\u6682\u65E0\u6536\u652F"}):null,o.data?.budgets.map(({budget:i,expense:p,remaining:d,exceeded:g})=>(0,fn.jsxs)("button",{type:"button",className:`planning-sidebar-tile planning-sidebar-budget${g?" is-exceeded":""}`,onClick:()=>a({finance:{kind:"budget",entityId:i.budget_id}}),children:[(0,fn.jsxs)("span",{className:"planning-sidebar-tile-heading",children:[(0,fn.jsx)("strong",{children:i.title}),(0,fn.jsx)("small",{children:i.category??"\u5168\u90E8\u5206\u7C7B"})]}),(0,fn.jsxs)("span",{className:"planning-sidebar-budget-period",children:[i.period_start_date," \u81F3"," ",ln(i.period_end_date,-1)]}),(0,fn.jsx)("span",{className:"planning-sidebar-progress",role:"progressbar","aria-label":`${i.title} \u5DF2\u7528\u9884\u7B97`,"aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":Ue(p,i.limit.amount),children:(0,fn.jsx)("i",{style:{width:`${Ue(p,i.limit.amount)}%`}})}),(0,fn.jsxs)("span",{className:"planning-sidebar-money-row",children:[(0,fn.jsxs)("span",{children:["\u5DF2\u7528 ",p]}),(0,fn.jsxs)("b",{children:[i.limit.currency," ",g?`\u8D85\u51FA ${d.replace(/^-/,"")}`:`\u5269\u4F59 ${d}`]})]})]},i.budget_id)),o.data!==null&&o.data.budgets.length===0?(0,fn.jsx)("p",{className:"planning-muted",children:"\u6682\u65E0\u8FDB\u884C\u4E2D\u7684\u9884\u7B97"}):null,o.data?.next_cursor!=null?(0,fn.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>a({view:"finance",financeSection:"budgets"}),children:"\u67E5\u770B\u5168\u90E8\u9884\u7B97"}):null,s.pending&&s.data===null||o.pending&&o.data===null?(0,fn.jsx)("p",{className:"planning-muted",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u6536\u652F\u4E0E\u9884\u7B97"}):null,s.error!==null||o.error!==null?(0,fn.jsx)("p",{className:"planning-error",role:"alert",children:tn(s.error??o.error)}):null,(0,fn.jsx)(Di,{runtime:n,timeZone:t,onOpen:a})]})}function Me(n,e,t){let r=Kn(t),a=new Map(e.map(l=>[l,[]]));for(let l of n){if(l.kind==="task"){l.task_date!==null&&a.has(l.task_date)&&a.get(l.task_date)?.push({item:l,timeLabel:_t[l.task_status??"todo"],sortTime:Number.MAX_SAFE_INTEGER});continue}let s=l.schedule,o=s?.kind==="timed"?r(s.start_unix_ms):null,i=s?.kind==="timed"?r(s.end_unix_ms-1):null;for(let p of e){let d=s?.kind==="all_day"?s.start_date<=p&&p<s.end_date:o!==null&&i!==null&&o.date<=p&&p<=i.date;if(!d)continue;let g="\u5168\u5929";if(d&&s?.kind==="all_day"&&(g="\u5168\u5929"),d&&s?.kind==="timed"&&o!==null&&i!==null){let b=r(s.end_unix_ms);g=o.date===p?b.date===p?`${o.time} - ${b.time}`:`${o.time} \u8D77`:b.date===p?`\u81F3 ${b.time}`:"\u6301\u7EED"}a.get(p)?.push({item:l,timeLabel:g,sortTime:d&&s?.kind==="timed"?s.start_unix_ms:-1})}}for(let l of a.values())l.sort((s,o)=>s.sortTime-o.sortTime||s.item.title.localeCompare(o.item.title,"zh-CN")||s.item.item_id.localeCompare(o.item.item_id));return a}function rt(n){return n===null?"\u672A\u5B89\u6392":n.kind==="all_day"?"\u5168\u5929":Kn(n.time_zone)(n.start_unix_ms).time}var Wt=Object.freeze({event:"\u65E5\u7A0B",task:"\u4EFB\u52A1"}),_t=Object.freeze({todo:"\u5F85\u529E",in_progress:"\u8FDB\u884C\u4E2D",completed:"\u5DF2\u5B8C\u6210"});function Ke(n){return`occurrence:${n.series_id}:${n.occurrence_id}`}function lt(n,e,t,r,a,l=!1){let s=new Set(e.map(i=>i.item_id));return[...n.filter(i=>!s.has(i.item_id)&&(l&&i.kind!=="task"||!i.effectively_archived)&&(r||i.task_status!=="completed")&&(a==="all"||i.kind===a)),...t.filter(i=>i.status!=="deleted"&&(i.status!=="archived"||l)&&(r||i.status==="pending"||l&&i.status==="archived")&&(a==="all"||i.kind===a)).map(i=>({item_id:Ke(i),kind:i.kind,title:i.title,body_preview:"",notes_preview:"",schedule:i.schedule,task_status:null,parent_task_id:null,task_date:null,task_has_children:!1,effectively_archived:i.status==="archived",completed_at_unix_ms:null,archived_at_unix_ms:null,updated_at_unix_ms:0,revision:i.revision}))]}function Fi(n){let e=n,t=e?.change_cursor,r=e?.finance?.projection;if(!Number.isSafeInteger(t)||t<0||!r||[e.calendar,e.tasks,e.recurrences,r,r.records,r.budgets].some(a=>!a||a.change_cursor!==t))throw new Error("planning.projection_inconsistent");return e}function Ei(n){let e=[];for(let r=n.range.start_date;r<n.range.end_date;r=ln(r,1))e.push(r);let t=lt(n.calendar.items,n.recurrences.series,n.recurrences.occurrences,!1,"event");return{dates:e,entries:Me(t,e,n.range.time_zone),occurrences:new Map(n.recurrences.occurrences.map(r=>[Ke(r),r])),progress:new Map(n.tasks.task_progress.map(r=>[r.task_id,r]))}}function Mi(n){return!n||n.total_leaf_tasks===0?null:Math.round(100*n.completed_leaf_tasks/n.total_leaf_tasks)}function zi(n){if(!/^\d+(?:\.\d{1,4})?$/.test(n))throw new Error("planning.invalid_amount");let[e,t=""]=n.split(".");return BigInt(e)*10000n+BigInt(t.padEnd(4,"0"))}function Ai(n,e){let t=zi(n),r=t+zi(e);return r===0n?null:Number(t*10000n/r)/100}var L=E(J(),1);function $i(n){let e=(0,Oi.createRoot)(n),t=()=>{};function r(){let[a,l]=(0,ue.useState)(0),[s,o]=(0,ue.useState)({}),[i,p]=(0,ue.useState)(!1),d=(0,ue.useRef)(0),g=(0,ue.useRef)(null),b=(0,ue.useRef)(null),m=()=>{Yn("presentation.scroll_intercept",{disallow:!1}).catch(()=>{})},N=u=>{let R=u.target.closest(".projection-scroll");if(!R||R.scrollHeight<=R.clientHeight||u.touches.length!==1){b.current=null,m();return}b.current={panel:R,startY:u.touches[0].clientY,released:!1}},v=u=>{let R=b.current;if(!R||R.released||u.touches.length!==1)return;let S=u.touches[0].clientY-R.startY;if(Math.abs(S)<8)return;(S>0?R.panel.scrollTop<=1:R.panel.scrollTop+R.panel.clientHeight>=R.panel.scrollHeight-1)&&(R.released=!0,m())};t=()=>l(u=>u+1),(0,ue.useEffect)(()=>{let u=!0;return Yn("presentation.sidebar").then(Fi).then(R=>{u&&o({data:R})}).catch(()=>{u&&o(R=>({...R,error:!0}))}),()=>{u=!1}},[a]);let c=u=>{let R=++d.current;p(!1),Yn("presentation.open",u).catch(()=>{R===d.current&&p(!0)})},y=s.data;if((0,ue.useEffect)(()=>{let u=g.current;if(!u||typeof ResizeObserver!="function")return;let R=0,S=new ResizeObserver(()=>{let M=Math.ceil(u.getBoundingClientRect().height);!Number.isFinite(M)||M<=0||M>4096||M===R||(R=M,Yn("presentation.sidebar_height",{height:M}).catch(()=>{}))});return S.observe(u),()=>S.disconnect()},[!!y]),!y)return(0,L.jsx)("p",{className:"sidebar-notice",role:"status",children:s.error?"\u8BA1\u5212\u6682\u65F6\u65E0\u6CD5\u8BFB\u53D6":"\u6B63\u5728\u8BFB\u53D6\u8BA1\u5212"});let f=Ei(y),_=y.range.start_date,j=y.calendar.next_cursor!=null||y.recurrences.has_more;return(0,L.jsxs)("section",{ref:g,className:"planning-compact","aria-label":"\u8BA1\u5212\u6A21\u5757\u6458\u8981",onTouchStart:N,onTouchMove:v,onTouchEnd:()=>{b.current=null},onTouchCancel:()=>{b.current=null},children:[s.error&&(0,L.jsx)("p",{className:"sidebar-notice",role:"alert",children:"\u5237\u65B0\u5931\u8D25\uFF0C\u5F53\u524D\u4E3A\u4E0A\u6B21\u8BFB\u53D6\u5185\u5BB9"}),i&&(0,L.jsx)("p",{className:"sidebar-notice",role:"alert",children:"\u65E0\u6CD5\u6253\u5F00\uFF0C\u8BF7\u91CD\u65B0\u9009\u62E9"}),(0,L.jsxs)("section",{className:"projection-section","aria-label":"\u8BA1\u5212",children:[(0,L.jsxs)("header",{children:[(0,L.jsxs)("h2",{children:[(0,L.jsx)(Pe,{size:16}),"\u8BA1\u5212"]}),(0,L.jsx)("button",{title:"\u6253\u5F00\u8BA1\u5212","aria-label":"\u6253\u5F00\u8BA1\u5212",onClick:()=>c({view:"plans"}),children:(0,L.jsx)(le,{size:17})})]}),(0,L.jsxs)("div",{className:"projection-scroll plan-scroll",tabIndex:0,"aria-label":"\u4ECA\u65E5\u4E0E\u672A\u6765\u8BA1\u5212",children:[f.dates.map(u=>{let R=f.entries.get(u)??[];return R.length===0&&u!==_?null:(0,L.jsxs)("div",{className:"plan-date-group",children:[(0,L.jsx)("p",{className:"projection-date",children:u===_?"\u4ECA\u65E5":u.slice(5).replace("-","/")}),R.length===0&&(0,L.jsx)("p",{className:"sidebar-notice",children:j?"\u66F4\u591A\u8BA1\u5212\u8BF7\u6253\u5F00\u67E5\u770B":"\u4ECA\u65E5\u6682\u65E0\u8BA1\u5212"}),R.map(({item:S,timeLabel:M})=>{let D=f.occurrences.get(S.item_id),A=D?{seriesId:D.series_id,occurrenceId:D.occurrence_id}:{itemId:S.item_id,view:"plans"};return(0,L.jsxs)("button",{className:`projection-plan-row ${u===_?"is-today":"is-future"}`,"data-item-id":S.item_id,title:`${S.title} \xB7 ${u} ${M}`,onClick:()=>c(A),children:[(0,L.jsx)("i",{className:"status-dot","aria-hidden":"true"}),(0,L.jsx)("span",{children:S.title}),(0,L.jsx)("small",{children:M})]},S.item_id)})]},u)}),(0,L.jsx)("button",{className:"projection-more",onClick:()=>c({view:"plans"}),children:j?"\u66F4\u591A\u8BA1\u5212 \xB7 \u67E5\u770B\u5168\u90E8":"\u67E5\u770B\u5168\u90E8\u8BA1\u5212"})]})]}),(0,L.jsxs)("section",{className:"projection-section","aria-label":"\u4EFB\u52A1",children:[(0,L.jsxs)("header",{children:[(0,L.jsxs)("h2",{children:[(0,L.jsx)(Ie,{size:16}),"\u4EFB\u52A1"]}),(0,L.jsx)("button",{title:"\u6253\u5F00\u4EFB\u52A1","aria-label":"\u6253\u5F00\u4EFB\u52A1",onClick:()=>c({view:"tasks"}),children:(0,L.jsx)(le,{size:17})})]}),(0,L.jsxs)("div",{className:"projection-scroll task-scroll",tabIndex:0,"aria-label":"\u4EFB\u52A1\u8FDB\u5EA6",children:[y.tasks.items.map(u=>{let R=f.progress.get(u.item_id),S=Mi(R);return(0,L.jsxs)("button",{className:`projection-task-row is-${u.task_status}`,"data-task-id":u.item_id,title:u.title,onClick:()=>c({itemId:u.item_id,view:"tasks"}),children:[(0,L.jsxs)("span",{className:"task-title",children:[(0,L.jsx)("strong",{children:u.title}),(0,L.jsx)("small",{children:S===null?"\u6682\u65E0\u6709\u6548\u5B50\u4EFB\u52A1":`${S}%`})]}),(0,L.jsx)("span",{className:"task-progress",role:"progressbar","aria-label":`${u.title} \u603B\u8FDB\u5EA6`,"aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":S??void 0,"aria-valuetext":R?`${R.completed_leaf_tasks}/${R.total_leaf_tasks} \u53F6\u4EFB\u52A1\u5B8C\u6210`:"\u8FDB\u5EA6\u6682\u4E0D\u53EF\u7528",children:(0,L.jsx)("i",{style:{width:`${S??0}%`}})})]},u.item_id)}),y.tasks.items.length===0&&(0,L.jsx)("p",{className:"sidebar-notice",children:"\u6682\u65E0\u4EFB\u52A1"}),(0,L.jsx)("button",{className:"projection-more",onClick:()=>c({view:"tasks"}),children:y.tasks.next_cursor?"\u66F4\u591A\u4EFB\u52A1 \xB7 \u67E5\u770B\u5168\u90E8":"\u67E5\u770B\u5168\u90E8\u4EFB\u52A1"})]})]}),(0,L.jsxs)("section",{className:"projection-section","aria-label":"\u8BB0\u8D26",children:[(0,L.jsxs)("header",{children:[(0,L.jsxs)("h2",{children:[(0,L.jsx)(Ft,{size:16}),"\u8BB0\u8D26"]}),(0,L.jsx)("button",{title:"\u6253\u5F00\u8BB0\u8D26","aria-label":"\u6253\u5F00\u8BB0\u8D26",onClick:()=>c({view:"finance",financeSection:"records"}),children:(0,L.jsx)(le,{size:17})})]}),(0,L.jsxs)("div",{className:"projection-scroll money-scroll",tabIndex:0,"aria-label":"\u672C\u6708\u6536\u652F\u4E0E\u9884\u7B97",children:[y.finance.projection.totals.map(u=>{let R=Ai(u.income,u.expense);return(0,L.jsxs)("button",{className:"projection-money-row",title:`\u672C\u6708 ${u.currency} \u6536\u652F`,onClick:()=>c({view:"finance",financeSection:"records"}),children:[(0,L.jsx)("span",{className:"money-chart",role:"img","aria-label":`${u.currency} \u672C\u6708\u6536\u5165 ${u.income}\uFF0C\u652F\u51FA ${u.expense}`,children:(0,L.jsx)("span",{className:`money-pie ${R===null?"is-empty":""}`,style:R===null?void 0:{background:`conic-gradient(#168976 0% ${R}%, #e28b66 ${R}% 100%)`},children:(0,L.jsx)("span",{children:(0,L.jsx)("b",{children:R===null?"0":`${Math.round(R)}%`})})})}),(0,L.jsxs)("span",{className:"money-numbers",children:[(0,L.jsxs)("strong",{children:[u.currency," ",(0,L.jsx)("small",{children:"\u672C\u6708"})]}),(0,L.jsxs)("span",{children:[(0,L.jsx)("i",{className:"status-dot income"}),"\u6536\u5165 ",(0,L.jsx)("b",{children:u.income})]}),(0,L.jsxs)("span",{children:[(0,L.jsx)("i",{className:"status-dot expense"}),"\u652F\u51FA ",(0,L.jsx)("b",{children:u.expense})]}),(0,L.jsxs)("small",{children:["\u51C0\u6536\u652F ",u.net]})]})]},u.currency)}),y.finance.projection.totals.length===0&&(0,L.jsxs)("button",{className:"projection-money-row",onClick:()=>c({view:"finance",financeSection:"records"}),children:[(0,L.jsx)("span",{className:"money-chart",children:(0,L.jsx)("span",{className:"money-pie is-empty",children:(0,L.jsx)("span",{children:(0,L.jsx)("b",{children:"0"})})})}),(0,L.jsxs)("span",{className:"money-numbers",children:[(0,L.jsx)("strong",{children:"\u672C\u6708\u6536\u652F"}),(0,L.jsx)("small",{children:"\u6682\u65E0\u8BB0\u5F55"})]})]}),y.finance.projection.budgets.budgets.map(({budget:u,expense:R,remaining:S,exceeded:M})=>(0,L.jsxs)("button",{className:`projection-budget-row ${M?"is-exceeded":""}`,onClick:()=>c({budgetId:u.budget_id}),children:[(0,L.jsxs)("span",{className:"task-title",children:[(0,L.jsx)("strong",{children:u.title}),(0,L.jsx)("small",{children:u.limit.currency})]}),(0,L.jsxs)("small",{children:[u.period_start_date," \u81F3 ",u.period_end_date,"\uFF08\u4E0D\u542B\uFF09"]}),(0,L.jsx)("span",{className:"task-progress",role:"progressbar","aria-label":`${u.title} \u5DF2\u7528\u9884\u7B97`,"aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":Ue(R,u.limit.amount),children:(0,L.jsx)("i",{style:{width:`${Ue(R,u.limit.amount)}%`}})}),(0,L.jsxs)("small",{children:["\u5DF2\u7528 ",R," \xB7 ",M?`\u8D85\u51FA ${S.replace(/^-/,"")}`:`\u5269\u4F59 ${S}`]})]},u.budget_id)),(0,L.jsx)("button",{className:"projection-more",onClick:()=>c({view:"finance",financeSection:"budgets"}),children:y.finance.projection.budgets.next_cursor?"\u66F4\u591A\u9884\u7B97 \xB7 \u67E5\u770B\u5168\u90E8":"\u67E5\u770B\u9884\u7B97"})]})]})]})}return e.render((0,L.jsx)(r,{})),{dispose:()=>e.unmount(),refresh:()=>t(),setDisplayPercent:a=>{n.dataset.displayPercent=String(a)}}}function Ia(n){if(n===null||typeof n!="object"||Array.isArray(n))return null;let e=n;return Object.keys(e).length!==2||typeof e.scope_key!="string"||!Number.isSafeInteger(e.change_cursor)||e.change_cursor<0?null:Object.freeze({scopeKey:e.scope_key,changeCursor:e.change_cursor})}function Ht(n,e=!0,t){if(!n)throw new Error("planning.mobile_scope_invalid");let r=!1,a=0,l=e,s=t?.scopeKey===n&&Number.isSafeInteger(t.changeCursor)&&t.changeCursor>=0?t.changeCursor:0,o,i=new Set,p=d=>{if(r||!l||d?.scopeKey!==n||!Number.isSafeInteger(d.changeCursor)||d.changeCursor<0||d.changeCursor<=s)return!1;s=d.changeCursor;let g=a,b=Object.freeze({scopeKey:n,changeCursor:s});for(let m of Array.from(i)){if(r||!l||g!==a)break;if(i.has(m))try{m(b)}catch{}}return!0};return{receive:p,subscribe(d){if(r)throw new Error("planning.scope_closed");return i.add(d),()=>{i.delete(d)}},setForeground(d){r||l===d||(l=d,a+=1,o=void 0)},refresh(d){if(r||!l)return Promise.resolve(!1);if(o!==void 0)return o;let g=a,b=(async()=>{try{let m=await d();if(r||!l||g!==a)return!1;let N=Ia(m);return N!==null&&p(N)}catch{return!1}})();return o=b,b.finally(()=>{o===b&&(o=void 0)}),b},dispose(){r||(r=!0,a+=1,o=void 0,i.clear())}}}var Lr=E(Ya());var Ae=E(_n()),Vt=(0,Ae.createContext)(null);function Li(n){let e=(0,Ae.useContext)(Vt);(0,Ae.useLayoutEffect)(()=>e?.registerPage(n))}function oe(n){let e=(0,Ae.useContext)(Vt);(0,Ae.useLayoutEffect)(()=>e?.registerEditor(n))}var bn=E(_n());var ot=E(_n());var me=E(J());function qi({range:n,anchor:e,today:t,timeZone:r,items:a,selectedDate:l,onSelectDate:s,onReschedule:o,occurrenceStates:i}){let p=(0,ot.useRef)(null),[d,g]=(0,ot.useState)(null),b=(0,ot.useMemo)(()=>Me(a,n.dates,r),[a,n.dates,r]);return(0,me.jsxs)("section",{className:"planning-calendar planning-calendar--month","aria-label":"\u6708\u65E5\u5386",children:[["\u4E00","\u4E8C","\u4E09","\u56DB","\u4E94","\u516D","\u65E5"].map(m=>(0,me.jsx)("span",{className:"planning-calendar-weekday","aria-hidden":"true",children:m},m)),n.dates.map(m=>{let N=Mt(m),v=Et(m),c=b.get(m)??[];return(0,me.jsxs)("button",{type:"button",className:`planning-calendar-day planning-month-cell${m===t?" is-today":""}${m===l?" is-selected":""}${d===m?" is-drop-target":""}${m.slice(0,7)!==e.slice(0,7)?" is-outside":""}`,"aria-label":`${m} ${N.weekday}${c.length?`\uFF0C${c.map(y=>y.item.title).join("\u3001")}`:"\uFF0C\u65E0\u5B89\u6392"}`,"aria-pressed":m===l,onClick:()=>s(m),onDragOver:y=>{p.current!==null&&o!==void 0&&(y.preventDefault(),y.dataTransfer.dropEffect="move",g(m))},onDrop:y=>{let f=p.current;p.current=null,g(null),f!==null&&o!==void 0&&(y.preventDefault(),f.fromDate!==m&&o({...f,toDate:m}))},onDragEnd:()=>{p.current=null,g(null)},children:[(0,me.jsx)("span",{className:"planning-month-day-number",children:N.day}),v!==null?(0,me.jsx)("span",{className:"planning-month-lunar",title:v,children:v.endsWith("\u521D\u4E00")?v.replace(/初一$/,""):v.replace(/^.*月/,"")}):(0,me.jsx)("span",{className:"planning-month-lunar"}),(0,me.jsxs)("span",{className:"planning-month-titles",children:[c.slice(0,c.length>3?2:3).map(y=>{let f=y.item.effectively_archived||i?.get(y.item.item_id)==="archived";return(0,me.jsx)("span",{className:`planning-month-title planning-month-title--${y.item.kind}${f?" is-ended":""}`,title:`${y.item.title}${f?" \xB7 \u5DF2\u7ED3\u675F":""}`,draggable:o!==void 0&&!f,onDragStart:_=>{if(f||o===void 0){_.preventDefault();return}_.dataTransfer.effectAllowed="move",_.dataTransfer.setData("text/plain","planning-schedule"),p.current={itemId:y.item.item_id,revision:y.item.revision,fromDate:m}},children:y.item.title},y.item.item_id)}),c.length>3?(0,me.jsxs)("span",{className:"planning-month-more",children:["+",c.length-2]}):null]})]},m)})]})}function He(n,e,t){return{kind:n,title:"",body:"",notes:"",scheduleMode:n==="event"?"all_day":"none",startDate:e,endDate:e,startTime:"09:00",endTime:"10:00",timeZone:t,parentTaskId:"",taskDate:"",startChoiceMs:null,endChoiceMs:null}}function ee(n,e,t){let r=He(n.kind,e,t),a=n.schedule,l=a?.kind==="timed"?Kn(a.time_zone)(a.start_unix_ms):null,s=a?.kind==="timed"?Kn(a.time_zone)(a.end_unix_ms):null;return{...r,title:n.title,body:n.body,notes:n.notes,scheduleMode:a?.kind??"none",startDate:a?.kind==="all_day"?a.start_date:l?.date??e,endDate:a?.kind==="all_day"?ln(a.end_date,-1):s?.date??e,startTime:l?.time??r.startTime,endTime:s?.time??r.endTime,timeZone:a?.kind==="timed"?a.time_zone:t,parentTaskId:n.parent_task_id??"",taskDate:n.task_date??""}}var We=class extends Error{constructor(t,r){super("Choose an explicit instant for this local time");this.field=t;this.candidates=r;this.name="PlanningTimeResolutionRequired"}field;candidates;code="planning.time_ambiguous"};async function ji(n,e,t){let r=await n.resolveLocalTime({local_date_time:`${t==="start"?e.startDate:e.endDate}T${t==="start"?e.startTime:e.endTime}`,time_zone:e.timeZone});if(r.status==="nonexistent")throw In("planning.time_nonexistent");if(r.status==="unique")return r.candidate.unix_ms;let a=t==="start"?e.startChoiceMs:e.endChoiceMs;if(a!==null&&r.candidates.some(l=>l.unix_ms===a))return a;throw new We(t,r.candidates)}function Qr(n,e){return n.scheduleMode===e.scheduleMode&&n.startDate===e.startDate&&n.endDate===e.endDate&&n.startTime===e.startTime&&n.endTime===e.endTime&&n.timeZone===e.timeZone}async function st(n,e,t){if(e.kind!=="event"||e.scheduleMode==="none")return null;if(t!==null&&Qr(e,ee(t,e.startDate,e.timeZone)))return t.schedule===null?null:{...t.schedule};if(e.scheduleMode==="all_day"){let l=ln(e.endDate,1);if(e.startDate>=l)throw In("planning.duration_invalid");return ln(e.startDate,0),{kind:"all_day",start_date:e.startDate,end_date:l}}let r=await ji(n,e,"start"),a=await ji(n,e,"end");if(a<=r)throw In("planning.duration_invalid");return{kind:"timed",start_unix_ms:r,end_unix_ms:a,time_zone:e.timeZone}}function Yt(n){let e=Math.abs(n);return`UTC${n<0?"-":"+"}${String(Math.floor(e/3600)).padStart(2,"0")}:${String(Math.floor(e%3600/60)).padStart(2,"0")}`}async function za(n,e,t,r,a){if(e.schedule===null)throw In("planning.schedule_required");let l=di(t,r),s=ee(e,t,a),o=await st(n,{...s,startDate:ln(s.startDate,l),endDate:ln(s.endDate,l),startChoiceMs:null,endChoiceMs:null},e);if(o===null)throw In("planning.schedule_required");return o}var Ve=E(_n());var se=E(J()),Zr={event_create:"\u65B0\u5EFA\u65E5\u7A0B",event_update:"\u66F4\u65B0\u65E5\u7A0B",task_create:"\u65B0\u5EFA\u4EFB\u52A1",task_update:"\u66F4\u65B0\u4EFB\u52A1",task_complete:"\u66F4\u6539\u4EFB\u52A1\u5B8C\u6210\u72B6\u6001",item_archive:"\u5F52\u6863\u8BB0\u5F55",item_restore:"\u6062\u590D\u8BB0\u5F55",item_delete:"\u6C38\u4E45\u5220\u9664\u8BB0\u5F55"};function Jt({runtime:n}){let e=(0,Ve.useCallback)(i=>mi(n,i),[n]),t=(0,Ve.useCallback)(()=>$t(n),[n]),r=(0,Ve.useSyncExternalStore)(e,t,t),[a,l]=(0,Ve.useState)(null),s=r.filter(i=>i.status!=="running");if(s.length===0)return null;let o=async(i,p)=>{if($t(n).find(d=>d.mutationId===i.mutationId)?.status==="uncertain"){Be(n,{...i,status:"running"}),l(null);try{if(p)await _e(n,i.mutationId,i.action,i.send);else{let d=await n.operationGet({mutation_id:i.mutationId});d.receipt!==null&&d.receipt.action===i.action&&d.receipt.mutation_id===i.mutationId?ze(n,i.mutationId,{mutationId:i.mutationId,status:"committed",receipt:d.receipt}):Be(n,{...i,status:"uncertain"})}}catch(d){$t(n).some(g=>g.mutationId===i.mutationId)&&Be(n,{...i,status:"uncertain"}),l(d)}}};return(0,se.jsxs)("section",{className:"planning-pending-operations","aria-label":"\u5F85\u786E\u8BA4\u64CD\u4F5C",children:[(0,se.jsx)("h3",{children:"\u5F85\u786E\u8BA4\u64CD\u4F5C"}),s.map(i=>(0,se.jsxs)("div",{className:"planning-pending-operation",children:[(0,se.jsxs)("span",{children:[Zr[i.action],i.status==="resolving"?" \xB7 \u6B63\u5728\u786E\u8BA4":""]}),(0,se.jsx)("code",{children:i.mutationId}),(0,se.jsxs)("div",{className:"planning-actions",children:[(0,se.jsxs)("button",{type:"button",className:"planning-text-button",disabled:i.status==="resolving",onClick:()=>{o(i,!1)},children:[(0,se.jsx)(Tn,{size:13,"aria-hidden":"true"}),"\u67E5\u8BE2\u7ED3\u679C"]}),(0,se.jsx)("button",{type:"button",className:"planning-text-button",disabled:i.status==="resolving",onClick:()=>{o(i,!0)},children:"\u91CD\u8BD5\u540C\u6B21\u64CD\u4F5C"})]})]},i.mutationId)),a!==null?(0,se.jsx)("p",{className:"planning-error",role:"alert",children:tn(a)}):null]})}var Oe=E(_n());var Xr=[[[0],"\u6674"],[[1,2],"\u591A\u4E91"],[[3],"\u9634"],[[45,48],"\u96FE"],[[51,53,55,56,57],"\u6BDB\u6BDB\u96E8"],[[61,63,65,66,67,80,81,82],"\u96E8"],[[71,73,75,77,85,86],"\u96EA"],[[95,96,99],"\u96F7\u96E8"]];function Bi(n,e,t){if(n?.status!=="ready")return null;let r=l=>Xr.find(([s])=>s.includes(l))?.[1]??"\u5929\u6C14";if(e===t&&n.current?.date===e)return`${r(n.current.code)} ${Math.round(n.current.temperatureC)}\xB0C`;let a=n.forecast.find(l=>l.date===e);return a===void 0?null:`${r(a.code)} ${Math.round(a.minC)}\u2013${Math.round(a.maxC)}\xB0C`}var xn=E(J());function nl({runtime:n,entry:e,itemId:t,onEdit:r}){let a=(0,Oe.useRef)(null),[l,s]=(0,Oe.useState)(!1);(0,Oe.useEffect)(()=>{let p=a.current;if(p===null)return;if(typeof IntersectionObserver>"u"){s(!0);return}let d=new IntersectionObserver(g=>{g.some(b=>b.isIntersecting)&&(s(!0),d.disconnect())},{rootMargin:"160px"});return d.observe(p),()=>d.disconnect()},[]);let o=mn(n,`agenda:item:${t}`,()=>n.get({item_id:t}),l),i=o.data?.item.notes??e.item.notes_preview??"";return(0,xn.jsx)("li",{ref:a,className:`planning-agenda-entry planning-agenda-entry--${e.item.kind}`,children:(0,xn.jsxs)("div",{className:"planning-agenda-row",children:[(0,xn.jsxs)("span",{className:"planning-agenda-time",children:[(0,xn.jsx)("span",{children:e.timeLabel}),e.item.effectively_archived?(0,xn.jsxs)("small",{className:"planning-ended-label",children:[(0,xn.jsx)("i",{"aria-hidden":"true"}),e.item.kind==="event"?"\u5DF2\u7ED3\u675F":"\u5DF2\u5F52\u6863"]}):null]}),(0,xn.jsxs)("div",{className:"planning-agenda-content",children:[(0,xn.jsxs)("div",{className:"planning-agenda-title-line",children:[e.item.kind==="task"?(0,xn.jsx)(ti,{size:14,"aria-hidden":"true"}):null,(0,xn.jsx)("strong",{children:e.item.title})]}),i!==""?(0,xn.jsx)("p",{className:"planning-agenda-notes",children:i}):null,o.error!==null?(0,xn.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(o.error)," ",(0,xn.jsx)("button",{type:"button",className:"planning-text-button",onClick:o.refresh,children:"\u91CD\u8BD5\u5907\u6CE8"})]}):null]}),(0,xn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u7F16\u8F91","aria-label":`${e.item.title} \u7F16\u8F91`,onClick:r,children:(0,xn.jsx)(zt,{size:15})})]})})}function Fa({runtime:n,range:e,timeZone:t,items:r,onSelect:a,onCreate:l,resolveItemId:s,dayFooter:o,financialDates:i,contentResolved:p,showEmptyDays:d=!1,today:g="",weather:b,onRefreshWeather:m}){let N=(0,Oe.useMemo)(()=>Me(r,e.dates,t),[r,e.dates,t]),v=e.dates.filter(c=>d||(N.get(c)?.length??0)>0||i.has(c));return(0,xn.jsxs)("section",{className:`planning-agenda${d?" planning-selected-day":""}`,"aria-label":d?"\u5F53\u65E5\u5B89\u6392":"\u65E5\u671F\u8BA1\u5212",children:[v.map(c=>{let y=Mt(c),f=Et(c),_=Bi(b,c,g);return(0,xn.jsxs)("section",{className:"planning-agenda-day","aria-label":`${c} \u8BA1\u5212`,children:[(0,xn.jsxs)("header",{children:[(0,xn.jsxs)("div",{className:"planning-agenda-date",children:[(0,xn.jsxs)("h2",{children:[(0,xn.jsx)("span",{className:"planning-agenda-date-title",children:je(c)})," ",(0,xn.jsx)("span",{children:y.weekday})]}),f!==null||_!==null?(0,xn.jsxs)("p",{children:[[f,_].filter(Boolean).join(" \xB7 "),_!==null?(0,xn.jsxs)("small",{className:"planning-weather-attribution",children:["Open-Meteo",b?.stale?" \xB7 \u65E7":""]}):null]}):null,d&&(b?.refreshStatus==="failed"||b?.status==="unavailable")?(0,xn.jsx)("p",{className:"planning-weather-status",role:"status",children:"\u672A\u80FD\u83B7\u53D6\u5929\u6C14\u4FE1\u606F"}):null]}),(0,xn.jsxs)("div",{className:"planning-agenda-day-actions",children:[o(c),m!==void 0?(0,xn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5237\u65B0\u5929\u6C14","aria-label":"\u5237\u65B0\u5929\u6C14",disabled:b?.refreshStatus==="loading",onClick:m,children:(0,xn.jsx)(Tn,{size:16})}):null,(0,xn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u65B0\u5EFA\u65E5\u7A0B","aria-label":`${c} \u65B0\u5EFA\u65E5\u7A0B`,onClick:()=>l(c),children:(0,xn.jsx)(Sn,{size:17})})]})]}),(0,xn.jsx)("ul",{children:N.get(c)?.map(j=>(0,xn.jsx)(nl,{runtime:n,entry:j,itemId:s(j.item.item_id),onEdit:()=>a(j.item.item_id)},j.item.item_id))}),p&&(N.get(c)?.length??0)===0?(0,xn.jsx)("p",{className:"planning-empty planning-day-empty",children:"\u5F53\u5929\u6682\u65E0\u5B89\u6392"}):null]},c)}),p&&v.length===0?(0,xn.jsx)("p",{className:"planning-empty",children:"\u672C\u6708\u6682\u65E0\u8BA1\u5212"}):null]})}var ct=E(J());function Gi({summary:n,onOpen:e}){return n===void 0||n.record_count===0?null:(0,ct.jsx)("button",{type:"button",className:"planning-day-finance","aria-label":"\u67E5\u770B\u5F53\u5929\u6536\u652F",title:"\u67E5\u770B\u5F53\u5929\u6536\u652F",onClick:e,children:n.totals.map(t=>(0,ct.jsxs)("span",{children:[(0,ct.jsxs)("strong",{children:[t.currency," ",t.net.startsWith("-")||/^0(?:\.0+)?$/.test(t.net)?t.net:`+${t.net}`]}),(0,ct.jsxs)("small",{children:["\u6536\u5165 ",t.income," \xB7 \u652F\u51FA ",t.expense]})]},t.currency))})}var wn=E(_n());var Jn=E(_n());var Ea=E(_n());var rn=E(J()),Ui=[["mon","\u4E00"],["tue","\u4E8C"],["wed","\u4E09"],["thu","\u56DB"],["fri","\u4E94"],["sat","\u516D"],["sun","\u65E5"]],el=Array.from({length:31},(n,e)=>e+1);function Ki(n){return n.includes("nonexistent")||n.includes("gap")?"\u8DF3\u8FC7\u4E0D\u5B58\u5728\u7684\u5F53\u5730\u65F6\u95F4":n.includes("ambiguous")?"\u91CD\u53E0\u65F6\u95F4\u91C7\u7528\u8F83\u65E9\u4E00\u6B21":n.includes("month")||n.includes("date")?"\u8DF3\u8FC7\u4E0D\u5B58\u5728\u7684\u65E5\u671F":n}function Qt(n){ln(n,0);let e=new Date(`${n}T12:00:00Z`).getUTCDay();return{mode:"interval",frequency:"weekly",interval:"1",weekdays:[Ui[(e+6)%7]?.[0]??"mon"],monthDays:[Number(n.slice(8,10))],untilDate:"",count:"",dates:[n]}}function Wi(n,e){let t=Qt(e);return n.kind==="fixed_dates"?{...t,mode:"fixed_dates",dates:n.dates}:{...t,frequency:n.frequency,interval:String(n.interval),weekdays:n.weekdays,monthDays:n.month_days.length>0?n.month_days:t.monthDays,untilDate:n.until_date??"",count:n.count===null?"":String(n.count)}}function Ma(n){if(n.mode==="fixed_dates"){if(n.dates.length===0)throw In("planning.recurrence_dates_required");return{kind:"fixed_dates",dates:[...new Set(n.dates)].sort()}}let e=Number(n.interval),t=n.count===""?null:Number(n.count);if(!Number.isSafeInteger(e)||e<1||e>65535||t!==null&&(!Number.isSafeInteger(t)||t<1||t>4294967295))throw In("planning.request_invalid");if(n.frequency==="monthly"&&n.monthDays.length===0||n.frequency==="weekly"&&n.weekdays.length===0)throw In("planning.recurrence_dates_required");return{kind:"interval",frequency:n.frequency,interval:e,weekdays:n.frequency==="weekly"?[...n.weekdays]:[],month_days:n.frequency==="monthly"?[...n.monthDays]:[],count:t,until_date:n.untilDate===""?null:n.untilDate}}function Hi({value:n,onChange:e,disabled:t=!1}){let[r,a]=(0,Ea.useState)(""),[l,s]=(0,Ea.useState)("1"),o=(i,p)=>e({...n,[i]:p});return(0,rn.jsxs)("fieldset",{className:"planning-fields planning-repeat-rule",disabled:t,children:[(0,rn.jsxs)("div",{className:"planning-field-grid",children:[(0,rn.jsxs)("label",{className:"planning-field",children:["\u91CD\u590D\u65B9\u5F0F",(0,rn.jsxs)("select",{value:n.mode,onChange:i=>o("mode",i.currentTarget.value),children:[(0,rn.jsx)("option",{value:"interval",children:"\u6309\u95F4\u9694\u91CD\u590D"}),(0,rn.jsx)("option",{value:"fixed_dates",children:"\u6307\u5B9A\u65E5\u671F"})]})]}),n.mode==="interval"?(0,rn.jsxs)(rn.Fragment,{children:[(0,rn.jsxs)("label",{className:"planning-field",children:["\u5355\u4F4D",(0,rn.jsxs)("select",{value:n.frequency,onChange:i=>o("frequency",i.currentTarget.value),children:[(0,rn.jsx)("option",{value:"daily",children:"\u5929"}),(0,rn.jsx)("option",{value:"weekly",children:"\u5468"}),(0,rn.jsx)("option",{value:"monthly",children:"\u6708"}),(0,rn.jsx)("option",{value:"yearly",children:"\u5E74"}),(0,rn.jsx)("option",{value:"hourly",children:"\u5C0F\u65F6"}),(0,rn.jsx)("option",{value:"minutely",children:"\u5206\u949F"})]})]}),(0,rn.jsxs)("label",{className:"planning-field",children:["\u95F4\u9694",(0,rn.jsx)("input",{type:"number",min:1,max:65535,step:1,value:n.interval,onChange:i=>o("interval",i.currentTarget.value)})]})]}):null]}),n.mode==="interval"&&n.frequency==="weekly"?(0,rn.jsxs)("fieldset",{className:"planning-weekday-fields",children:[(0,rn.jsx)("legend",{children:"\u6BCF\u5468"}),Ui.map(([i,p])=>(0,rn.jsxs)("label",{children:[(0,rn.jsx)("input",{type:"checkbox",checked:n.weekdays.includes(i),onChange:d=>o("weekdays",d.currentTarget.checked?[...n.weekdays,i]:n.weekdays.filter(g=>g!==i))}),p]},i))]}):null,n.mode==="interval"&&n.frequency==="monthly"?(0,rn.jsxs)("div",{className:"planning-repeat-date-list",children:[(0,rn.jsxs)("label",{className:"planning-field",children:["\u6BCF\u6708\u65E5\u671F",(0,rn.jsxs)("select",{value:l,onChange:i=>s(i.currentTarget.value),children:[el.map(i=>(0,rn.jsxs)("option",{value:i,children:[i," \u65E5"]},i)),(0,rn.jsx)("option",{value:"-1",children:"\u6700\u540E\u4E00\u5929"})]})]}),(0,rn.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u6DFB\u52A0\u6BCF\u6708\u65E5\u671F",title:"\u6DFB\u52A0\u6BCF\u6708\u65E5\u671F",disabled:n.monthDays.includes(Number(l)),onClick:()=>o("monthDays",[...n.monthDays,Number(l)]),children:(0,rn.jsx)(Sn,{size:15})}),(0,rn.jsx)("ul",{children:n.monthDays.map(i=>(0,rn.jsxs)("li",{children:[(0,rn.jsx)("span",{children:i===-1?"\u6700\u540E\u4E00\u5929":`${i} \u65E5`}),(0,rn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u79FB\u9664","aria-label":`\u79FB\u9664\u6BCF\u6708${i===-1?"\u6700\u540E\u4E00\u5929":`${i}\u65E5`}`,onClick:()=>o("monthDays",n.monthDays.filter(p=>p!==i)),children:(0,rn.jsx)(Un,{size:13})})]},i))})]}):null,n.mode==="fixed_dates"?(0,rn.jsxs)("div",{className:"planning-repeat-date-list",children:[(0,rn.jsxs)("label",{className:"planning-field",children:["\u65E5\u671F",(0,rn.jsx)("input",{type:"date",value:r,onChange:i=>a(i.currentTarget.value)})]}),(0,rn.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u6DFB\u52A0\u91CD\u590D\u65E5\u671F",title:"\u6DFB\u52A0\u91CD\u590D\u65E5\u671F",disabled:r===""||n.dates.includes(r),onClick:()=>{o("dates",[...n.dates,r].sort()),a("")},children:(0,rn.jsx)(Sn,{size:15})}),(0,rn.jsx)("ul",{children:n.dates.map(i=>(0,rn.jsxs)("li",{children:[(0,rn.jsx)("span",{children:i}),(0,rn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u79FB\u9664","aria-label":`\u79FB\u9664${i}`,onClick:()=>o("dates",n.dates.filter(p=>p!==i)),children:(0,rn.jsx)(Un,{size:13})})]},i))})]}):(0,rn.jsxs)("div",{className:"planning-field-grid",children:[(0,rn.jsxs)("label",{className:"planning-field",children:["\u7ED3\u675F\u65E5\u671F",(0,rn.jsx)("input",{type:"date",value:n.untilDate,onChange:i=>o("untilDate",i.currentTarget.value)})]}),(0,rn.jsxs)("label",{className:"planning-field",children:["\u6700\u591A\u6B21\u6570",(0,rn.jsx)("input",{type:"number",min:1,max:4294967295,step:1,value:n.count,onChange:i=>o("count",i.currentTarget.value)})]})]})]})}var vn=E(J());function Vi({runtime:n,item:e,date:t,timeZone:r,disabled:a,onSeries:l,onStateChange:s}){let[o,i]=(0,Jn.useState)(()=>Qt(t)),[p,d]=(0,Jn.useState)(null),[g,b]=(0,Jn.useState)(null),[m,N]=(0,Jn.useState)(!1),[v,c]=(0,Jn.useState)(!1),[y,f]=(0,Jn.useState)(null),[_,j]=(0,Jn.useState)(null),u=Mn(n),R=(0,Jn.useRef)(!1),S=(0,Jn.useRef)(0),M=mn(n,`series:${e.item_id}:${t}`,()=>n.recurrenceList({archive:"active",range:{start_date:t,end_date:ln(t,7),time_zone:r},limit:100,item_id:e.item_id})),D=M.data?.series.find(h=>h.item_id===e.item_id)??null;(0,Jn.useEffect)(()=>{l?.(D)},[l,D]),(0,Jn.useEffect)(()=>{if(!R.current&&M.data!==null&&!M.pending){R.current=!0;let h=D===null?Qt(t):Wi(D.rule,t);i(h),f(JSON.stringify(h)),j(D?.revision??null)}},[t,M.data,M.pending,D]),(0,Jn.useEffect)(()=>{s?.({dirty:y!==null&&y!==JSON.stringify(o),busy:u.busy||m,uncertain:u.uncertain})},[y,o,u.busy,u.uncertain,s,m]),(0,Jn.useEffect)(()=>()=>{S.current+=1},[]);let A=a||u.frozen||M.pending||m,V=async()=>{if(e.schedule===null||m)return;let h=++S.current;N(!0),b(null);try{let I=Ma(o),B=e.schedule.kind==="timed"?e.schedule.time_zone:D?.time_zone??r,G=await n.recurrencePreview({rule:I,anchor_schedule:e.schedule,time_zone:B,range:{start_date:t,end_date:ln(t,I.kind==="interval"&&I.frequency==="yearly"?366*6:I.kind==="interval"&&(I.frequency==="hourly"||I.frequency==="minutely")?7:366),time_zone:B},limit:6});h===S.current&&d(G)}catch(I){h===S.current&&b(I)}finally{h===S.current&&N(!1)}},C=async()=>{if(!(e.schedule===null||A))try{let h={mutation_id:Cn(),item_id:e.item_id,expected_series_revision:_,rule:Ma(o),anchor_schedule:e.schedule,time_zone:e.schedule.kind==="timed"?e.schedule.time_zone:D?.time_zone??r};await u.execute({mutationId:h.mutation_id,operation:"planning.recurrence.set",label:"\u4FEE\u6539\u91CD\u590D\u89C4\u5219",send:()=>n.recurrenceSet(h),lookup:()=>n.scheduleOperationGet({mutation_id:h.mutation_id})},()=>{R.current=!1,M.refresh(),d(null),f(JSON.stringify(o))})}catch(h){b(h)}},z=async h=>{if(D===null||A)return;let I={mutation_id:Cn(),series_id:D.series_id,expected_revision:D.revision,state:h};await u.execute({mutationId:I.mutation_id,operation:"planning.recurrence.state",label:"\u8C03\u6574\u91CD\u590D\u72B6\u6001",send:()=>n.recurrenceState(I),lookup:()=>n.scheduleOperationGet({mutation_id:I.mutation_id})},()=>{R.current=!1,c(!1),M.refresh()})};return(0,vn.jsxs)("details",{className:"planning-advanced planning-repeat-panel",children:[(0,vn.jsxs)("summary",{children:[(0,vn.jsx)(si,{size:14,"aria-hidden":"true"}),"\u91CD\u590D",D===null?"":D.state==="active"?" \xB7 \u542F\u7528":D.state==="paused"?" \xB7 \u5DF2\u6682\u505C":" \xB7 \u5DF2\u505C\u6B62"]}),e.schedule===null?(0,vn.jsx)("p",{className:"planning-muted",children:"\u5C1A\u672A\u5B89\u6392\u65F6\u95F4"}):(0,vn.jsxs)(vn.Fragment,{children:[(0,vn.jsx)(Hi,{value:o,disabled:A||M.data===null,onChange:h=>{i(h),d(null),b(null)}}),(0,vn.jsxs)("div",{className:"planning-actions",children:[(0,vn.jsxs)("button",{type:"button",className:"planning-button",disabled:A||m,onClick:()=>{V()},children:[(0,vn.jsx)(Tn,{size:14}),"\u9884\u89C8\u65E5\u671F"]}),(0,vn.jsxs)("button",{type:"button",className:"planning-button",disabled:A||M.data===null,onClick:()=>{C()},children:[(0,vn.jsx)(ne,{size:14}),"\u4FDD\u5B58\u91CD\u590D"]}),D!==null&&D.state!=="stopped"?(0,vn.jsxs)(vn.Fragment,{children:[(0,vn.jsx)("button",{type:"button",className:"planning-icon-button",title:D.state==="active"?"\u6682\u505C\u6574\u7EC4":"\u6062\u590D\u6574\u7EC4","aria-label":D.state==="active"?"\u6682\u505C\u6574\u7EC4":"\u6062\u590D\u6574\u7EC4",disabled:A,onClick:()=>{z(D.state==="active"?"paused":"active")},children:D.state==="active"?(0,vn.jsx)(li,{size:14}):(0,vn.jsx)(oi,{size:14})}),(0,vn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u505C\u6B62\u6574\u7EC4","aria-label":"\u505C\u6B62\u6574\u7EC4",disabled:A,onClick:()=>c(!0),children:(0,vn.jsx)(ci,{size:14})})]}):null]}),p!==null?(0,vn.jsxs)("ul",{className:"planning-preview-list",children:[p.schedules.map(h=>(0,vn.jsxs)("li",{children:[h.kind==="all_day"?h.start_date:Kn(h.time_zone)(h.start_unix_ms).date," ","\xB7 ",rt(h)]},JSON.stringify(h))),p.schedules.length===0?(0,vn.jsx)("li",{children:"\u8303\u56F4\u5185\u6682\u65E0\u53D1\u751F"}):null,p.warning_codes.length>0?(0,vn.jsx)("li",{className:"planning-notice",children:p.warning_codes.map(Ki).join("\uFF1B")}):null]}):null]}),M.error!==null?(0,vn.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(M.error)," ",(0,vn.jsx)("button",{type:"button",className:"planning-text-button",onClick:M.refresh,children:"\u91CD\u8BD5"})]}):null,g!==null?(0,vn.jsx)("p",{className:"planning-error",role:"alert",children:tn(g)}):null,(0,vn.jsx)(An,{state:u}),v?(0,vn.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,vn.jsx)("p",{children:"\u505C\u6B62\u540E\u7EED\u91CD\u590D\uFF1F\u5DF2\u53D1\u751F\u8BB0\u5F55\u5C06\u4FDD\u7559\u3002"}),(0,vn.jsxs)("div",{className:"planning-actions",children:[(0,vn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>c(!1),children:"\u53D6\u6D88"}),(0,vn.jsx)("button",{type:"button",className:"planning-button",disabled:u.frozen,onClick:()=>{z("stopped")},children:"\u505C\u6B62\u6574\u7EC4"})]})]}):null]})}async function Zt(n,e,t){if(e.title.trim()==="")throw In("planning.title_required");if(t?.effectively_archived)throw In("planning.item_archived");e.kind==="task"&&e.taskDate!==""&&ln(e.taskDate,0);let r=await st(n,e,t),a=Cn(),l={mutation_id:a,title:e.title.trim(),notes:e.notes};if(e.kind==="event"){if(r===null)throw In("planning.request_invalid");if(t===null){let p={...l,schedule:r};return{mutationId:a,action:"event_create",send:()=>n.eventCreate(p)}}let i={...l,schedule:r,precondition:he(t)};return{mutationId:a,action:"event_update",send:()=>n.eventUpdate(i)}}let s={...l,body:e.body,parent_task_id:e.parentTaskId||null,task_date:e.taskDate||null};if(t===null)return{mutationId:a,action:"task_create",send:()=>n.taskCreate(s)};let o={...s,precondition:he(t)};return{mutationId:a,action:"task_update",send:()=>n.taskUpdate(o)}}function Xt(n,e,t){let r=Cn(),a={mutation_id:r,precondition:he(e)};if((t==="complete"||t==="reopen")&&(e.kind!=="task"||e.task_has_children||e.effectively_archived))throw In("planning.task_not_leaf");return t==="complete"||t==="reopen"?{mutationId:r,action:"task_complete",send:()=>n.taskComplete({...a,completed:t==="complete"})}:t==="archive"?{mutationId:r,action:"item_archive",send:()=>n.archive(a)}:t==="delete"?{mutationId:r,action:"item_delete",send:()=>n.itemDelete(a)}:{mutationId:r,action:"item_restore",send:()=>n.restore(a)}}var Pn=E(_n());var On=E(_n());function Aa(n,e){return{key:n,parent_key:e,title:"",body:"",notes:"",task_date:null}}function wt(n,e=new Set){let t=new Map,r=new Set;for(let o of n){if(r.has(o.key))throw new Error("\u4EFB\u52A1\u6807\u8BC6\u91CD\u590D");r.add(o.key);let i=t.get(o.parent_key)??[];i.push(o),t.set(o.parent_key,i)}let a=t.get(null)??[];if(a.length!==1)throw new Error("\u4EFB\u52A1\u5FC5\u987B\u5305\u542B\u4E00\u4E2A\u4E3B\u4EFB\u52A1");let l=[{node:a[0],depth:0,visible:!0}],s=[];for(;l.length>0;){let o=l.pop();if(s.length>=n.length)throw new Error("\u4EFB\u52A1\u5C42\u7EA7\u4E0D\u80FD\u5FAA\u73AF");let i=t.get(o.node.key)??[];s.push({...o,hasChildren:i.length>0});for(let p=i.length-1;p>=0;p-=1)l.push({node:i[p],depth:o.depth+1,visible:o.visible&&!e.has(o.node.key)})}if(s.length!==n.length)throw new Error("\u4EFB\u52A1\u5C42\u7EA7\u4E0D\u5B8C\u6574\u6216\u5B58\u5728\u5FAA\u73AF");return s}function Rt(n,e){let t=wt(n),r=t.findIndex(l=>l.node.key===e);if(r<0)return new Set;let a=new Set([e]);for(let l=r+1;l<t.length&&t[l].depth>t[r].depth;l+=1)a.add(t[l].node.key);return a}function Yi(n,e,t){let r=n.find(l=>l.key===e);if(r===void 0||r.parent_key===null||!n.some(l=>l.key===t)||Rt(n,e).has(t))return n;let a=n.map(l=>l.key===e?{...l,parent_key:t}:l);return wt(a),a}function Ji(n,e){let t=n.find(a=>a.key===e);if(t===void 0||t.parent_key===null)return n;let r=Rt(n,e);return n.filter(a=>!r.has(a.key))}function Ct(n,e,t){let r=n.findIndex(i=>i.key===e);if(r<0)return n;let a=n.map((i,p)=>({node:i,position:p})).filter(i=>i.node.parent_key===n[r].parent_key),l=a.findIndex(i=>i.position===r),s=a[l+t];if(s===void 0)return n;let o=[...n];return[o[r],o[s.position]]=[o[s.position],o[r]],o}function Qi(n){if(n.length===0||n.length>5e3)return{key:n[0]?.key??"",message:"\u4EFB\u52A1\u6570\u91CF\u987B\u5728 1 \u81F3 5000 \u9879\u4E4B\u95F4"};try{wt(n)}catch(t){return{key:n[0].key,message:t.message}}let e=t=>new TextEncoder().encode(t).byteLength;for(let t of n){if(t.title.trim()==="")return{key:t.key,message:"\u8BF7\u586B\u5199\u4EFB\u52A1\u6807\u9898"};if(e(t.title)>1024)return{key:t.key,message:"\u4EFB\u52A1\u6807\u9898\u8FC7\u957F"};if(e(t.body)>16384||e(t.notes)>16384)return{key:t.key,message:"\u4EFB\u52A1\u5185\u5BB9\u6216\u5907\u6CE8\u8FC7\u957F"};if(t.task_date!==null&&(!/^\d{4}-\d{2}-\d{2}$/.test(t.task_date)||!Number.isFinite(Date.parse(`${t.task_date}T00:00:00Z`))||new Date(`${t.task_date}T00:00:00Z`).toISOString().slice(0,10)!==t.task_date))return{key:t.key,message:"\u9884\u671F\u622A\u6B62\u65E5\u671F\u65E0\u6548"}}return e(JSON.stringify(n))>2096640?{key:n[0].key,message:"\u8FD9\u7EC4\u4EFB\u52A1\u5185\u5BB9\u8FC7\u5927\uFF0C\u8BF7\u7F29\u5C0F\u672C\u6B21\u65B0\u5EFA\u8303\u56F4"}:null}function Zi(n,e,t){let r=!1,a=()=>{if(r)throw Object.assign(new Error("Planning scope closed"),{code:"planning.scope_closed"})},l=(o,i)=>{if(o!==null){if(o.mutation_id!==i||o.action!=="task_tree_create"||!Number.isSafeInteger(o.change_cursor)||o.change_cursor<0||typeof o.root_task_id!="string"||o.task_ids===null||typeof o.task_ids!="object"||!Object.values(o.task_ids).includes(o.root_task_id))throw new Error("Planning task tree receipt mismatch");r||t({scopeKey:n.scopeKey,changeCursor:o.change_cursor})}},s=n.dispose;return Object.assign(n,{async taskTreeCreate(o){a();let i=await e("planning.task.tree.create",o);if(i.receipt?.task_ids===null||typeof i.receipt?.task_ids!="object")throw new Error("Planning task tree receipt is incomplete");let p=o.nodes.map(d=>i.receipt.task_ids[d.key]);if(Object.keys(i.receipt.task_ids).length!==o.nodes.length||p.some(d=>typeof d!="string"||d==="")||new Set(p).size!==p.length)throw new Error("Planning task tree receipt is incomplete");return l(i.receipt,o.mutation_id),i},async taskTreeOperationGet(o){a();let i=await e("planning.task.tree.operation.get",o);return l(i.receipt,o.mutation_id),i},dispose(){r||(r=!0,s())}})}function Xi(n){if(!("taskTreeCreate"in n)||typeof n.taskTreeCreate!="function"||!("taskTreeOperationGet"in n)||typeof n.taskTreeOperationGet!="function")throw Object.assign(new Error("Task tree creation unavailable"),{code:"planning.storage_unavailable"});return n}var W=E(J());function Oa({runtime:n,target:e,onClose:t,navigationRequested:r=!1,onNavigationConfirmed:a,onNavigationCancelled:l}){let[s,o]=(0,On.useState)(()=>[Aa("root",null)]),[i,p]=(0,On.useState)("root"),[d,g]=(0,On.useState)(new Set),[b,m]=(0,On.useState)(null),[N,v]=(0,On.useState)(null),[c,y]=(0,On.useState)(null),[f,_]=(0,On.useState)(!1),j=(0,On.useRef)(null),u=(0,On.useRef)(new Map),R=(0,On.useRef)("root"),S=(0,On.useRef)(!1),M="parentTaskId"in e?e.parentTaskId??null:null,D=mn(n,`task-draft-parent:${M??"none"}`,()=>n.get({item_id:M??""}),M!==null),A=Mn(n),V=(0,On.useMemo)(()=>wt(s,d),[s,d]),C=s.find(P=>P.key===i)??s[0],z=f||A.frozen,h=s.length>1||s.some(P=>P.title!==""||P.body!==""||P.notes!==""||P.task_date!==null),I=Rt(s,C.key),B=V.filter(P=>!I.has(P.node.key)),G=V.find(P=>P.node.key===C.key),O=s.find(P=>P.key===C.parent_key)?.title,Y=s.find(P=>P.key===c),$=c===null?0:Rt(s,c).size;(0,On.useLayoutEffect)(()=>{let P=j.current;return P!==null&&!P.open&&P.showModal(),()=>P?.close()},[]),(0,On.useLayoutEffect)(()=>{R.current!==null&&(u.current.get(R.current)?.focus(),R.current=null)},[s.length,i]),(0,On.useEffect)(()=>{!r||z||(h?v("navigate"):a?.())},[r,z,h,a]);let un=()=>{z||(h?v("close"):t())};oe(un);let k=(P,Z)=>{z||(o(yn=>yn.map(kn=>kn.key===P?{...kn,...Z}:kn)),m(null),A.clearError())},dn=P=>{if(z||P===null)return;if(s.length>=5e3){m("\u672C\u6B21\u65B0\u5EFA\u6700\u591A 5000 \u9879\u4EFB\u52A1");return}let Z=Cn();o(yn=>[...yn,Aa(Z,P)]),g(yn=>{let kn=new Set(yn);return kn.delete(P),kn}),R.current=Z,p(Z),m(null)},an=()=>{if(Y===void 0||Y.parent_key===null){v(null),y(null);return}o(P=>Ji(P,Y.key)),p(Y.parent_key),v(null),y(null),m(null)},en=async()=>{if(S.current||A.frozen)return;let P=Qi(s);if(P!==null){m(P.message),p(P.key),g(new Set),R.current=P.key;return}S.current=!0,_(!0),m(null);try{if(M!==null&&(D.data===null||D.data.item.kind!=="task"||D.data.item.effectively_archived))throw new Error("\u7236\u4EFB\u52A1\u5C1A\u4E0D\u53EF\u7528\uFF0C\u8BF7\u91CD\u65B0\u8BFB\u53D6");let Z=Xi(n),yn={mutation_id:Cn(),parent_task_id:M,expected_parent_revision:M===null?null:D.data.item.revision,nodes:s.map(kn=>({...kn}))};await A.execute({mutationId:yn.mutation_id,operation:"task_tree_create",label:"\u521B\u5EFA\u4EFB\u52A1\u6811",send:()=>Z.taskTreeCreate(yn),lookup:()=>Z.taskTreeOperationGet({mutation_id:yn.mutation_id})},()=>t())}catch(Z){m(Z instanceof Error&&!("code"in Z)?Z.message:tn(Z))}finally{S.current=!1,_(!1)}};return(0,W.jsxs)("dialog",{ref:j,className:"planning-editor planning-task-draft-dialog","aria-label":"\u65B0\u5EFA\u4EFB\u52A1",onCancel:P=>{P.preventDefault(),un()},children:[(0,W.jsxs)("header",{className:"planning-editor-header",children:[(0,W.jsxs)("div",{children:[(0,W.jsx)("h2",{children:M===null?"\u65B0\u5EFA\u4EFB\u52A1":"\u65B0\u5EFA\u5B50\u4EFB\u52A1"}),(0,W.jsxs)("span",{className:"planning-draft-count",children:[s.length," \u9879",D.data?` \xB7 ${D.data.item.title}`:""]})]}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u5173\u95ED\u65B0\u5EFA\u4EFB\u52A1",title:"\u5173\u95ED",disabled:z,onClick:un,children:(0,W.jsx)(Un,{size:20})})]}),(0,W.jsxs)("div",{className:"planning-task-draft-workspace",children:[(0,W.jsx)("section",{className:"planning-draft-outline","aria-label":"\u4EFB\u52A1\u5C42\u7EA7",children:(0,W.jsx)("ul",{className:"planning-draft-tree","aria-label":"\u5F85\u521B\u5EFA\u4EFB\u52A1",children:V.filter(P=>P.visible).map(P=>(0,W.jsxs)("li",{"data-selected":P.node.key===i,style:{paddingInlineStart:Math.min(P.depth,4)*12},children:[(0,W.jsx)("button",{type:"button",className:"planning-icon-button planning-draft-expand","aria-label":`${d.has(P.node.key)?"\u5C55\u5F00":"\u6298\u53E0"}${P.node.title||"\u4EFB\u52A1"}`,title:d.has(P.node.key)?"\u5C55\u5F00\u5B50\u4EFB\u52A1":"\u6298\u53E0\u5B50\u4EFB\u52A1",disabled:z||!P.hasChildren,onClick:()=>g(Z=>{let yn=new Set(Z);return yn.has(P.node.key)?yn.delete(P.node.key):yn.add(P.node.key),yn}),children:P.hasChildren?d.has(P.node.key)?(0,W.jsx)(ae,{size:17}):(0,W.jsx)(nt,{size:17}):(0,W.jsx)("span",{className:"planning-draft-leaf"})}),(0,W.jsxs)("div",{className:"planning-draft-title",children:[(0,W.jsx)("input",{ref:Z=>{Z?u.current.set(P.node.key,Z):u.current.delete(P.node.key)},"aria-label":P.depth===0?"\u4E3B\u4EFB\u52A1\u6807\u9898":`\u5B50\u4EFB\u52A1\u6807\u9898 ${P.node.key}`,placeholder:P.depth===0?"\u4EFB\u52A1\u6807\u9898":"\u5B50\u4EFB\u52A1\u6807\u9898",value:P.node.title,disabled:z,maxLength:1024,onFocus:()=>p(P.node.key),onChange:Z=>k(P.node.key,{title:Z.currentTarget.value})}),P.node.key!==i&&(P.node.body||P.node.task_date)?(0,W.jsxs)("small",{onClick:()=>p(P.node.key),children:[P.node.task_date??"",P.node.task_date&&P.node.body?" \xB7 ":"",P.node.body.slice(0,64)]}):null,P.depth>4?(0,W.jsxs)("small",{children:["\u4E0A\u7EA7\uFF1A",s.find(Z=>Z.key===P.node.parent_key)?.title||"\u672A\u547D\u540D\u4EFB\u52A1"]}):null]}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":`\u4E3A${P.node.title||"\u4EFB\u52A1"}\u6DFB\u52A0\u5B50\u4EFB\u52A1`,title:"\u6DFB\u52A0\u5B50\u4EFB\u52A1",disabled:z,onClick:()=>dn(P.node.key),children:(0,W.jsx)(Sn,{size:17})})]},P.node.key))})}),(0,W.jsxs)("section",{className:"planning-draft-details","aria-label":"\u9009\u4E2D\u4EFB\u52A1\u8BE6\u60C5",children:[(0,W.jsxs)("div",{className:"planning-draft-selection",children:[(0,W.jsx)("strong",{children:C.title||(G.depth===0?"\u4E3B\u4EFB\u52A1":"\u65B0\u5B50\u4EFB\u52A1")}),O?(0,W.jsxs)("small",{children:["\u4E0A\u7EA7\uFF1A",O]}):null]}),(0,W.jsxs)("div",{className:"planning-draft-node-actions",children:[(0,W.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u6DFB\u52A0\u5B50\u4EFB\u52A1","aria-label":"\u6DFB\u52A0\u5B50\u4EFB\u52A1",disabled:z,onClick:()=>dn(C.key),children:(0,W.jsx)(Sn,{size:18})}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u6DFB\u52A0\u540C\u7EA7\u4EFB\u52A1","aria-label":"\u6DFB\u52A0\u540C\u7EA7\u4EFB\u52A1",disabled:z||C.parent_key===null,onClick:()=>dn(C.parent_key),children:(0,W.jsx)(ai,{size:18})}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u540C\u7EA7\u4E0A\u79FB","aria-label":"\u540C\u7EA7\u4E0A\u79FB",disabled:z||Ct(s,C.key,-1)===s,onClick:()=>o(P=>Ct(P,C.key,-1)),children:(0,W.jsx)(Za,{size:17})}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u540C\u7EA7\u4E0B\u79FB","aria-label":"\u540C\u7EA7\u4E0B\u79FB",disabled:z||Ct(s,C.key,1)===s,onClick:()=>o(P=>Ct(P,C.key,1)),children:(0,W.jsx)(Qa,{size:17})}),(0,W.jsx)("button",{type:"button",className:"planning-icon-button planning-draft-remove",title:"\u79FB\u9664\u6B64\u5206\u652F\u8349\u7A3F","aria-label":"\u79FB\u9664\u6B64\u5206\u652F\u8349\u7A3F",disabled:z||C.parent_key===null,onClick:()=>{y(C.key),v("remove")},children:(0,W.jsx)(pe,{size:17})})]}),(0,W.jsxs)("fieldset",{className:"planning-fields",disabled:z,children:[(0,W.jsxs)("label",{className:"planning-field",children:["\u4EFB\u52A1\u5185\u5BB9",(0,W.jsx)("textarea",{"aria-label":"\u4EFB\u52A1\u5185\u5BB9",rows:3,value:C.body,maxLength:16384,onChange:P=>k(C.key,{body:P.currentTarget.value})})]}),(0,W.jsxs)("label",{className:"planning-field",children:["\u5907\u6CE8",(0,W.jsx)("textarea",{"aria-label":"\u4EFB\u52A1\u5907\u6CE8",rows:2,value:C.notes,maxLength:16384,onChange:P=>k(C.key,{notes:P.currentTarget.value})})]}),(0,W.jsxs)("div",{className:"planning-draft-meta",children:[(0,W.jsxs)("label",{className:"planning-field",children:["\u9884\u671F\u622A\u6B62\u65E5\u671F",(0,W.jsx)("input",{type:"date","aria-label":"\u9884\u671F\u622A\u6B62\u65E5\u671F",value:C.task_date??"",onChange:P=>k(C.key,{task_date:P.currentTarget.value||null})})]}),C.parent_key!==null?(0,W.jsxs)("label",{className:"planning-field",children:["\u4E0A\u7EA7\u4EFB\u52A1",(0,W.jsx)("select",{"aria-label":"\u4E0A\u7EA7\u4EFB\u52A1",value:C.parent_key,onChange:P=>o(Z=>Yi(Z,C.key,P.currentTarget.value)),children:B.map(P=>(0,W.jsx)("option",{value:P.node.key,children:`${P.depth+1}. ${P.node.title||"\u672A\u547D\u540D\u4EFB\u52A1"}`},P.node.key))})]}):null]})]})]})]}),(0,W.jsxs)("footer",{className:"planning-draft-footer",children:[b!==null?(0,W.jsx)("p",{className:"planning-error",role:"alert",children:b}):null,D.error!==null?(0,W.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(D.error)," ",(0,W.jsx)("button",{type:"button",className:"planning-text-button",onClick:D.refresh,children:"\u91CD\u65B0\u8BFB\u53D6\u7236\u4EFB\u52A1"})]}):null,(0,W.jsx)(An,{state:A}),N!==null?(0,W.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,W.jsx)("p",{children:N==="remove"?`\u79FB\u9664\u201C${Y?.title||"\u672A\u547D\u540D\u4EFB\u52A1"}\u201D\u53CA\u5176 ${Math.max(0,$-1)} \u9879\u5B50\u4EFB\u52A1\u8349\u7A3F\uFF1F`:"\u653E\u5F03\u5C1A\u672A\u4FDD\u5B58\u7684\u4EFB\u52A1\u8349\u7A3F\uFF1F"}),(0,W.jsxs)("div",{className:"planning-actions",children:[(0,W.jsx)("button",{type:"button",className:"planning-button",disabled:z,onClick:()=>{N==="navigate"&&l?.(),v(null),y(null)},children:"\u4FDD\u7559"}),(0,W.jsx)("button",{type:"button",className:"planning-button",disabled:z,onClick:()=>N==="remove"?an():N==="navigate"?a?.():t(),children:N==="remove"?"\u79FB\u9664":"\u653E\u5F03"})]})]}):null,(0,W.jsxs)("div",{className:"planning-actions",children:[(0,W.jsx)("button",{type:"button",className:"planning-button",disabled:z,onClick:un,children:"\u53D6\u6D88"}),(0,W.jsxs)("button",{type:"button",className:"planning-button planning-button--primary",disabled:z||M!==null&&D.data===null,onClick:()=>{en()},children:[(0,W.jsx)(ne,{size:17}),z?"\u6B63\u5728\u4FDD\u5B58":`\u521B\u5EFA${s.length>1?` ${s.length} \u9879`:"\u4EFB\u52A1"}`]})]})]})]})}var Q=E(J());function al(n){let e=new Map;for(let t of n){let r=e.get(t.parent_task_id)??[];r.push(t),e.set(t.parent_task_id,r)}return e}function er(n,e,t,r=[]){let a=al(n),l=new Map;for(let p of r){let d=l.get(p.parentId)??[];d.push(p),l.set(p.parentId,d)}let s=n.find(p=>p.item_id===e),o=s===void 0?(l.get("")??[]).map(p=>({key:p.key,item:void 0,parentId:null,depth:0,visible:!0})).reverse():[{key:s.item_id,item:s,parentId:null,depth:0,visible:!0}],i=[];for(;o.length>0;){let p=o.pop();if(i.push(p),p.item===void 0)continue;let d=p.item.item_id,g=p.visible&&t(d),b=[...(a.get(d)??[]).map(m=>({key:m.item_id,item:m,parentId:d,depth:p.depth+1,visible:g})),...(l.get(d)??[]).map(m=>({key:m.key,item:void 0,parentId:d,depth:p.depth+1,visible:g}))];for(let m=b.length-1;m>=0;m-=1)o.push(b[m])}return i}function nr(n,e){return er(n,e,()=>!0).flatMap(t=>t.item===void 0?[]:[[t.item.item_id,t.item.parent_task_id,t.item.revision]]).sort((t,r)=>t[0].localeCompare(r[0]))}function tr(n){let[e,t]=(0,Pn.useState)(null);if(!("itemId"in n.target))return(0,Q.jsx)(Oa,{...n},JSON.stringify(n.target));let r=n.target.itemId;return e?.itemId===r?(0,Q.jsx)(Oa,{...n,target:{kind:"task",date:n.date,parentTaskId:e.parentId},onClose:()=>t(null)},e.parentId):(0,Q.jsx)(il,{...n,onCreateBranch:a=>t({itemId:r,parentId:a})},r)}function il({runtime:n,target:e,date:t,timeZone:r,onClose:a,navigationRequested:l=!1,onNavigationConfirmed:s,onNavigationCancelled:o,onCreateBranch:i}){let p="itemId"in e?e.itemId:e.parentTaskId,[d,g]=(0,Pn.useState)(p??null),[b,m]=(0,Pn.useState)(()=>"itemId"in e?[]:[{key:"new-root",parentId:e.parentTaskId??""}]),[N,v]=(0,Pn.useState)(new Map),[c,y]=(0,Pn.useState)(new Map),[f,_]=(0,Pn.useState)(null),[j,u]=(0,Pn.useState)(null),R=(0,Pn.useRef)(null),S=mn(n,`task-tree:${d??"new"}`,()=>n.taskTreeGet({task_id:d??""}),d!==null),M=S.data?.items??[],D=(0,Pn.useMemo)(()=>new Map(M.map(k=>[k.item_id,k])),[M]),A=new Map(S.data?.task_progress.map(k=>[k.task_id,k])??[]),V=M.find(k=>k.item_id===S.data?.root_task_id),C=new Set,z=p===void 0?void 0:D.get(p);for(;z!==void 0&&!C.has(z.item_id);)C.add(z.item_id),z=z.parent_task_id===null?void 0:D.get(z.parent_task_id);let h=Array.from(N.values()).some(k=>k.busy),I=Array.from(N.values()).some(k=>k.dirty||k.uncertain),B=(0,Pn.useCallback)((k,dn)=>v(an=>{let en=an.get(k);if(dn!==null&&en?.dirty===dn.dirty&&en.busy===dn.busy&&en.uncertain===dn.uncertain)return an;let P=new Map(an);return dn===null?P.delete(k):P.set(k,dn),P}),[]);(0,Pn.useLayoutEffect)(()=>{let k=R.current;return k!==null&&!k.open&&k.showModal(),()=>k?.close()},[]),(0,Pn.useEffect)(()=>{!l||h||(I?_("navigate"):s?.())},[l,h,I,s]);let G=()=>{h||(I?_("close"):a())};oe(G);let O=(k,dn)=>{m(an=>an.filter(en=>en.key!==k)),B(k,null),d===null?g(dn.item_id):S.refresh()},Y=k=>c.get(k)??(k===V?.item_id||C.has(k)),$=er(M,V?.item_id??null,Y,b),un=(k,dn)=>y(an=>an.get(k)===dn?an:new Map(an).set(k,dn));return(0,Q.jsxs)("dialog",{ref:R,className:"planning-editor planning-task-tree-dialog","aria-label":"\u4EFB\u52A1\u6811\u7F16\u8F91",onCancel:k=>{k.preventDefault(),G()},children:[(0,Q.jsxs)("header",{className:"planning-editor-header",children:[(0,Q.jsx)("h2",{children:V?.title??(d===null?"\u65B0\u5EFA\u4EFB\u52A1":"\u4EFB\u52A1\u8BE6\u60C5")}),(0,Q.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u5173\u95ED\u4EFB\u52A1\u8BE6\u60C5",title:"\u5173\u95ED",disabled:h,onClick:G,children:(0,Q.jsx)(Un,{size:18})})]}),(0,Q.jsxs)("div",{className:"planning-task-tree-body",children:[S.error!==null?(0,Q.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(S.error)," ",(0,Q.jsxs)("button",{type:"button",className:"planning-text-button",disabled:S.pending,onClick:S.refresh,children:[(0,Q.jsx)(Tn,{size:14}),"\u91CD\u8BD5"]})]}):null,d!==null&&S.data===null&&S.error===null?(0,Q.jsx)("p",{className:"planning-muted",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u5B8C\u6574\u4EFB\u52A1\u6811"}):null,(0,Q.jsx)("ul",{className:"planning-task-editor-tree",role:"tree","aria-label":"\u5B8C\u6574\u4EFB\u52A1\u5C42\u7EA7",children:$.map(k=>(0,Q.jsx)(rl,{runtime:n,nodeKey:k.key,date:t,timeZone:r,depth:k.depth,visible:k.visible,parentTitle:k.parentId===null?"":D.get(k.parentId)?.title??"",initiallyOpen:k.item===void 0||Y(k.key),onExpanded:un,onState:B,...k.item===void 0?{parentId:k.parentId??"",onSaved:dn=>O(k.key,dn),...k.parentId===null?{}:{onCancel:()=>{m(dn=>dn.filter(an=>an.key!==k.key)),B(k.key,null)}}}:{item:k.item,treeItems:M,deleteBlocked:h||I||S.pending,onReload:S.refresh,progress:A.get(k.item.item_id),onSaved:()=>S.refresh(),onDeleted:()=>{let dn=S.data?.root_task_id;k.item?.item_id===dn?a():dn!==void 0&&d!==dn?g(dn):S.refresh()},onAdd:()=>{I?(u(k.item.item_id),_("branch")):i(k.item.item_id)}}},k.key))}),f!==null?(0,Q.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,Q.jsx)("p",{children:"\u4ECD\u6709\u672A\u4FDD\u5B58\u6216\u672A\u786E\u8BA4\u7684\u4EFB\u52A1\u4FEE\u6539\uFF0C\u786E\u5B9A\u79BB\u5F00\uFF1F"}),(0,Q.jsxs)("div",{className:"planning-actions",children:[(0,Q.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{f==="navigate"&&o?.(),_(null)},children:"\u53D6\u6D88"}),(0,Q.jsx)("button",{type:"button",className:"planning-button",onClick:()=>f==="navigate"?s?.():f==="branch"&&j!==null?i(j):a(),children:"\u786E\u8BA4\u79BB\u5F00"})]})]}):null]})]})}function rl({runtime:n,nodeKey:e,item:t,parentId:r="",progress:a,date:l,timeZone:s,initiallyOpen:o=!1,depth:i,visible:p,parentTitle:d,treeItems:g=[],deleteBlocked:b=!1,onReload:m,onExpanded:N,onState:v,onSaved:c,onDeleted:y,onAdd:f,onCancel:_}){let j=()=>t===void 0?{...He("task",l,s),parentTaskId:r}:ee(t,l,s),[u,R]=(0,Pn.useState)(t??null),[S,M]=(0,Pn.useState)(j),[D,A]=(0,Pn.useState)(j),[V,C]=(0,Pn.useState)(o),[z,h]=(0,Pn.useState)(null),[I,B]=(0,Pn.useState)(null),[G,O]=(0,Pn.useState)(null),Y=Mn(n),$=(0,Pn.useRef)(!1),[un,k]=(0,Pn.useState)(!1),dn=(0,Pn.useRef)(null),an=JSON.stringify(D)!==JSON.stringify(S),en=Y.frozen||un,P=t?.effectively_archived??u?.effectively_archived??!1,Z=t!==void 0&&u!==null&&t.revision>u.revision;(0,Pn.useEffect)(()=>{v(e,{dirty:an,busy:Y.busy||un,uncertain:Y.uncertain})},[an,Y.busy,Y.uncertain,un,e,v]),(0,Pn.useEffect)(()=>()=>v(e,null),[e,v]),(0,Pn.useEffect)(()=>{if(t===void 0||an||en||u?.revision===t.revision&&u.effectively_archived===t.effectively_archived&&u.task_has_children===t.task_has_children)return;R(t);let w=ee(t,l,s);M(w),A(w)},[t,an,en,u?.revision,l,s]),(0,Pn.useEffect)(()=>{z!==null&&dn.current?.scrollIntoView({block:"nearest"})},[z]);let yn=(w,Nn)=>{A(Dn=>({...Dn,[w]:Nn})),O(null),Y.clearError()},kn=async w=>{if(!($.current||en||w==="delete"&&(I===null||b||an))){$.current=!0,k(!0),O(null);try{let Nn=u;if(w==="delete"&&I!==null){let te=await n.taskTreeGet({task_id:I.item.item_id});if(JSON.stringify(nr(te.items,I.item.item_id))!==JSON.stringify(I.branch))throw h(null),B(null),m?.(),In("planning.revision_conflict");Nn=I.item}let Dn=w==="save"?await Zt(n,D,u):Nn===null?null:Xt(n,Nn,w);if(Dn===null)return;h(null),await Y.execute({mutationId:Dn.mutationId,operation:Dn.action,label:w==="delete"?"\u5220\u9664\u4EFB\u52A1":"\u4FEE\u6539\u4EFB\u52A1",send:Dn.send,lookup:()=>n.operationGet({mutation_id:Dn.mutationId})},te=>{let Ne=te;if(w==="delete"){y?.();return}let Se=ee(Ne.item,l,s);R(Ne.item),M(Se),A(Se),h(null),c(Ne.item)})}catch(Nn){O(Nn)}finally{$.current=!1,k(!1)}}},Fn=a===void 0||a.total_leaf_tasks===0?0:Math.round(100*a.completed_leaf_tasks/a.total_leaf_tasks),$n=()=>{if(t===void 0)return;R(t);let w=ee(t,l,s);A(w),M(w),h(null)};return(0,Q.jsx)("li",{className:`planning-task-editor-node${P?" is-archived":""}`,role:"treeitem","aria-level":i+1,"aria-expanded":V,hidden:!p,style:{paddingInlineStart:Math.min(i,8)*12},children:(0,Q.jsxs)("details",{open:V,onToggle:w=>{C(w.currentTarget.open),N(e,w.currentTarget.open)},children:[(0,Q.jsxs)("summary",{children:[(0,Q.jsx)("strong",{children:D.title||"\u65B0\u4EFB\u52A1"}),u!==null?(0,Q.jsx)("span",{children:P?"\u5DF2\u5F52\u6863":`${Fn}%`}):null,i>8?(0,Q.jsxs)("small",{className:"planning-task-deep-parent",children:["\u7236\u4EFB\u52A1\uFF1A",d]}):null]}),V?(0,Q.jsxs)("form",{className:"planning-task-node-fields",onSubmit:w=>{w.preventDefault(),kn("save")},children:[(0,Q.jsxs)("fieldset",{className:"planning-fields",disabled:en||P,children:[(0,Q.jsxs)("label",{className:"planning-field",children:["\u6807\u9898",(0,Q.jsx)("input",{required:!0,maxLength:1024,value:D.title,onChange:w=>yn("title",w.currentTarget.value)})]}),(0,Q.jsxs)("label",{className:"planning-field",children:["\u4EFB\u52A1\u5185\u5BB9",(0,Q.jsx)("textarea",{"aria-label":"\u4EFB\u52A1\u5185\u5BB9",rows:3,maxLength:16384,value:D.body,onChange:w=>yn("body",w.currentTarget.value)})]}),(0,Q.jsxs)("label",{className:"planning-field",children:["\u5907\u6CE8",(0,Q.jsx)("textarea",{"aria-label":"\u4EFB\u52A1\u5907\u6CE8",rows:2,maxLength:16384,value:D.notes,onChange:w=>yn("notes",w.currentTarget.value)})]}),(0,Q.jsxs)("label",{className:"planning-field",children:["\u9884\u671F\u622A\u6B62\u65E5\u671F",(0,Q.jsx)("input",{"aria-label":"\u9884\u671F\u622A\u6B62\u65E5\u671F",type:"date",value:D.taskDate,onChange:w=>yn("taskDate",w.currentTarget.value)})]})]}),Z?(0,Q.jsxs)("p",{className:"planning-notice",children:["\u6B64\u4EFB\u52A1\u6709\u65B0\u7248\u672C\uFF0C\u5F53\u524D\u8F93\u5165\u672A\u88AB\u8986\u76D6\u3002",(0,Q.jsx)("button",{type:"button",className:"planning-text-button",disabled:en,onClick:()=>an?h("reload"):$n(),children:"\u8BFB\u53D6\u6700\u65B0\u7248\u672C"})]}):null,G!==null?(0,Q.jsx)("p",{className:"planning-error",role:"alert",children:tn(G)}):null,(0,Q.jsx)(An,{state:Y}),(0,Q.jsxs)("div",{className:"planning-actions",children:[P?u?.archived_at_unix_ms!=null?(0,Q.jsxs)("button",{type:"button",className:"planning-button",disabled:en,onClick:()=>{kn("restore")},children:[(0,Q.jsx)(tt,{size:14}),"\u6062\u590D"]}):null:(0,Q.jsxs)("button",{type:"submit",className:"planning-button planning-button--primary",disabled:en||D.title.trim()==="",children:[(0,Q.jsx)(ne,{size:14}),"\u4FDD\u5B58"]}),!P&&u!==null&&!u.task_has_children?(0,Q.jsxs)("label",{className:"planning-check-field",children:[(0,Q.jsx)("input",{type:"checkbox",checked:u.task_status==="completed",disabled:en||an,onChange:w=>{kn(w.currentTarget.checked?"complete":"reopen")}}),"\u5B8C\u6210"]}):null,!P&&u!==null?(0,Q.jsxs)("button",{type:"button",className:"planning-button",disabled:en,onClick:f,children:[(0,Q.jsx)(Sn,{size:14}),"\u5B50\u4EFB\u52A1"]}):null,u!==null?(0,Q.jsx)("button",{type:"button",className:"planning-icon-button planning-delete-button","aria-label":`\u5220\u9664\u4EFB\u52A1 ${u.title}`,title:b||an?"\u5148\u4FDD\u5B58\u6216\u786E\u8BA4\u4EFB\u52A1\u4FEE\u6539":"\u5220\u9664\u6B64\u4EFB\u52A1\u53CA\u5176\u5B50\u4EFB\u52A1",disabled:en||b||an,onClick:()=>{B({item:u,branch:nr(g,u.item_id)}),h("delete")},children:(0,Q.jsx)(pe,{size:17})}):null,_!==void 0?(0,Q.jsx)("button",{type:"button",className:"planning-button",disabled:en,onClick:_,children:"\u53D6\u6D88\u65B0\u5B50\u4EFB\u52A1"}):null]}),z!==null?(0,Q.jsxs)("div",{ref:dn,className:"planning-confirm",role:"alert",children:[(0,Q.jsx)("p",{children:z==="reload"?"\u653E\u5F03\u6B64\u4EFB\u52A1\u7684\u672A\u4FDD\u5B58\u4FEE\u6539\u5E76\u8BFB\u53D6\u6700\u65B0\u7248\u672C\uFF1F":`\u6C38\u4E45\u5220\u9664\u4EFB\u52A1\u201C${I?.item.title??""}\u201D\u53CA\u5176 ${Math.max(0,(I?.branch.length??1)-1)} \u4E2A\u5B50\u4EFB\u52A1\uFF1F`}),(0,Q.jsx)("button",{type:"button",className:"planning-button",disabled:en,onClick:()=>{h(null),B(null)},children:"\u53D6\u6D88"}),(0,Q.jsx)("button",{type:"button",className:"planning-button",disabled:en||z==="delete"&&(b||an),onClick:()=>z==="reload"?$n():void kn(z),children:"\u786E\u8BA4"})]}):null]}):null]})})}var F=E(J());function ar(n){let e="itemId"in n.target?n.target.itemId:null,t=mn(n.runtime,`editor-kind:${e??"new"}`,()=>n.runtime.get({item_id:e??""}),e!==null);return"kind"in n.target&&n.target.kind==="task"||t.data?.item.kind==="task"?(0,F.jsx)(tr,{...n}):(0,F.jsx)(ll,{...n})}function ll({runtime:n,target:e,date:t,timeZone:r,onClose:a,onSaved:l,onSelectItem:s,onCreateChild:o,navigationRequested:i=!1,onNavigationConfirmed:p,onNavigationCancelled:d}){let g="itemId"in e?e.itemId:null,b="date"in e?e.date:t,m="kind"in e?e.kind:"task",N="parentTaskId"in e?e.parentTaskId??"":"",v=(0,wn.useMemo)(()=>({...He(m,b,r),parentTaskId:N}),[m,b,N,r]),[c,y]=(0,wn.useState)(v),[f,_]=(0,wn.useState)(null),[j,u]=(0,wn.useState)(!1),[R,S]=(0,wn.useState)({dirty:!1,busy:!1,uncertain:!1}),[M,D]=(0,wn.useState)(null),[A,V]=(0,wn.useState)(null),C=(0,wn.useRef)(A);C.current=A;let z=(0,wn.useRef)(l);z.current=l;let[h,I]=(0,wn.useState)(null),[B,G]=(0,wn.useState)(null),O=(0,wn.useRef)(!0),Y=(0,wn.useRef)(!1),$=(0,wn.useRef)(!1),un=(0,wn.useRef)(null),k=(0,wn.useRef)(null),dn=(0,wn.useRef)(null),an=mn(n,`item:${g??"new"}`,()=>n.get({item_id:g??""}),g!==null),en=mn(n,`item:parent:${c.parentTaskId}`,()=>n.get({item_id:c.parentTaskId}),c.kind==="task"&&c.parentTaskId!=="");(0,wn.useEffect)(()=>(O.current=!0,()=>{O.current=!1}),[]),(0,wn.useEffect)(()=>Lt(n,X=>{!O.current||Y.current||C.current?.mutationId!==X.mutationId||(C.current=null,V(null),X.status==="committed"?(D(null),z.current(X.receipt.item)):D(X.error))}),[n]),(0,wn.useLayoutEffect)(()=>{let X=un.current;return X!==null&&!X.open&&X.showModal(),g===null&&k.current?.focus(),()=>{X?.close()}},[g]),(0,wn.useEffect)(()=>{an.data===null||$.current||($.current=!0,_(an.data.item),y(ee(an.data.item,b,r)))},[b,an.data,r]),(0,wn.useEffect)(()=>{B!==null&&dn.current?.scrollIntoView({block:"nearest"})},[B]);let P=M instanceof Ln,Z=j||P||R.busy||R.uncertain,yn=f?.effectively_archived??!1,kn=(0,wn.useMemo)(()=>f===null?v:ee(f,b,r),[b,v,f,r]),Fn=JSON.stringify(c)!==JSON.stringify(kn),$n=Fn||R.dirty,w=an.data?.item??null,Nn=f!==null&&w!==null&&w.revision>f.revision;(0,wn.useEffect)(()=>{!i||j||R.busy||($n||P||R.uncertain?G("navigate"):p?.())},[j,$n,i,p,R.busy,R.uncertain,P]);let Dn=(X,de)=>{y(Vn=>({...Vn,[X]:de,...["startDate","startTime","endDate","endTime","timeZone","scheduleMode"].includes(X)?{startChoiceMs:null,endChoiceMs:null}:{}})),V(null),I(null),D(null)},te=async(X,de=!1)=>{if(!Y.current){Y.current=!0,u(!0),D(null),I(null),G(null);try{let Vn=de&&A!==null?A:X==="save"?await Zt(n,c,f):f===null?null:Xt(n,f,X);if(Vn!==null){C.current=Vn,V(Vn);let pa=await _e(n,Vn.mutationId,Vn.action,Vn.send);O.current&&(V(null),D(null),z.current(pa.item))}}catch(Vn){O.current&&(D(Vn),Vn instanceof We&&I(Vn),Vn instanceof Ln||(C.current=null,V(null)),fi(Vn)&&an.refresh())}finally{Y.current=!1,O.current&&u(!1)}}},Ne=async()=>{if(!(A===null||Y.current)){Y.current=!0,u(!0);try{let X=await n.operationGet({mutation_id:A.mutationId});O.current&&X.receipt!==null&&X.receipt.action===A.action&&X.receipt.mutation_id===A.mutationId&&(ze(n,A.mutationId,{mutationId:A.mutationId,status:"committed",receipt:X.receipt}),D(null),V(null),z.current(X.receipt.item))}catch(X){O.current&&D(new Ln(A.mutationId,X))}finally{Y.current=!1,O.current&&u(!1)}}},Se=()=>{j||R.busy||($n||P||R.uncertain?G("discard"):a())};oe(Se);let Gn=()=>{w!==null&&(_(w),y(ee(w,b,r)),V(null),D(null),G(null))},Qe=X=>{X.preventDefault(),te("save")},En=an.data?.task_progress,Te=En==null||En.total_leaf_tasks===0?0:Math.round(100*En.completed_leaf_tasks/En.total_leaf_tasks);return(0,F.jsxs)("dialog",{ref:un,className:"planning-editor","aria-label":g===null?`\u65B0\u5EFA${Wt[c.kind]}`:"\u8BB0\u5F55\u8BE6\u60C5",onCancel:X=>{X.preventDefault(),Se()},children:[(0,F.jsxs)("header",{className:"planning-editor-header",children:[(0,F.jsxs)("div",{children:[(0,F.jsx)("span",{className:`planning-kind-label planning-kind-label--${c.kind}`,children:Wt[c.kind]}),(0,F.jsx)("h2",{children:g===null?N!==""?"\u65B0\u5EFA\u5B50\u4EFB\u52A1":`\u65B0\u5EFA${Wt[c.kind]}`:"\u8BB0\u5F55\u8BE6\u60C5"})]}),(0,F.jsxs)("div",{className:"planning-actions",children:[f?.kind==="event"?(0,F.jsx)("button",{type:"button",className:"planning-icon-button planning-delete-button",disabled:Z||$n,title:$n?"\u5148\u4FDD\u5B58\u4FEE\u6539":"\u5220\u9664\u65E5\u7A0B","aria-label":"\u5220\u9664\u65E5\u7A0B",onClick:()=>G("delete"),children:(0,F.jsx)(pe,{size:18})}):null,(0,F.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5173\u95ED","aria-label":"\u5173\u95ED\u8BE6\u60C5",disabled:j||R.busy,onClick:Se,children:(0,F.jsx)(Un,{size:18,"aria-hidden":"true"})})]})]}),g!==null&&f===null?(0,F.jsxs)("div",{className:"planning-editor-body",children:[an.error!==null?(0,F.jsx)("p",{className:"planning-error",role:"alert",children:tn(an.error)}):(0,F.jsx)("p",{className:"planning-muted",children:"\u6B63\u5728\u8BFB\u53D6"}),(0,F.jsxs)("button",{type:"button",className:"planning-button",onClick:an.refresh,disabled:an.pending,children:[(0,F.jsx)(Tn,{size:15,"aria-hidden":"true"}),"\u91CD\u8BD5"]})]}):(0,F.jsxs)("form",{className:"planning-editor-form",onSubmit:Qe,children:[(0,F.jsxs)("div",{className:"planning-editor-body",children:[yn?(0,F.jsx)("p",{className:"planning-notice",children:f?.kind==="event"?"\u5DF2\u7ED3\u675F":"\u5DF2\u5F52\u6863"}):null,Nn?(0,F.jsxs)("div",{className:"planning-notice",children:[(0,F.jsx)("span",{children:"\u8BB0\u5F55\u5DF2\u6709\u65B0\u7248\u672C\uFF0C\u4F60\u7684\u8F93\u5165\u5C1A\u672A\u8986\u76D6"}),(0,F.jsx)("button",{type:"button",className:"planning-text-button",disabled:Z,onClick:()=>G("reload"),children:"\u4EE5\u6700\u65B0\u7248\u672C\u91CD\u65B0\u7F16\u8F91"})]}):null,c.parentTaskId!==""?(0,F.jsxs)("div",{className:"planning-editor-parent",children:[(0,F.jsx)("span",{children:"\u7236\u4EFB\u52A1"}),(0,F.jsx)("button",{type:"button",className:"planning-text-button",disabled:Z||$n||s===void 0,onClick:()=>s?.(c.parentTaskId),children:en.data?.item.title??"\u6B63\u5728\u8BFB\u53D6"})]}):null,(0,F.jsxs)("label",{className:"planning-field",children:["\u6807\u9898",(0,F.jsx)("input",{ref:k,required:!0,maxLength:1024,value:c.title,disabled:Z||yn,onChange:X=>Dn("title",X.currentTarget.value)})]}),c.kind==="task"?(0,F.jsxs)("label",{className:"planning-field",children:["\u9884\u671F\u622A\u6B62\u65F6\u95F4",(0,F.jsx)("input",{type:"date",value:c.taskDate,disabled:Z||yn,onChange:X=>Dn("taskDate",X.currentTarget.value)})]}):(0,F.jsxs)("fieldset",{className:"planning-fields",disabled:Z||yn,children:[(0,F.jsx)("legend",{children:"\u65F6\u95F4\u5B89\u6392"}),(0,F.jsxs)("label",{className:"planning-field",children:["\u5B89\u6392",(0,F.jsxs)("select",{value:c.scheduleMode,onChange:X=>Dn("scheduleMode",X.currentTarget.value),children:[(0,F.jsx)("option",{value:"all_day",children:"\u5168\u5929"}),(0,F.jsx)("option",{value:"timed",children:"\u6307\u5B9A\u65F6\u95F4"})]})]}),(0,F.jsxs)("div",{className:"planning-field-grid",children:[(0,F.jsxs)("label",{className:"planning-field",children:["\u5F00\u59CB\u65E5\u671F",(0,F.jsx)("input",{type:"date",required:!0,value:c.startDate,onChange:X=>Dn("startDate",X.currentTarget.value)})]}),(0,F.jsxs)("label",{className:"planning-field",children:["\u7ED3\u675F\u65E5\u671F",(0,F.jsx)("input",{type:"date",required:!0,min:c.startDate,value:c.endDate,onChange:X=>Dn("endDate",X.currentTarget.value)})]}),c.scheduleMode==="timed"?(0,F.jsxs)(F.Fragment,{children:[(0,F.jsxs)("label",{className:"planning-field",children:["\u5F00\u59CB\u65F6\u95F4",(0,F.jsx)("input",{type:"time",required:!0,value:c.startTime,onChange:X=>Dn("startTime",X.currentTarget.value)})]}),(0,F.jsxs)("label",{className:"planning-field",children:["\u7ED3\u675F\u65F6\u95F4",(0,F.jsx)("input",{type:"time",required:!0,value:c.endTime,onChange:X=>Dn("endTime",X.currentTarget.value)})]}),(0,F.jsxs)("label",{className:"planning-field planning-field--wide",children:["\u65F6\u533A",(0,F.jsx)("input",{required:!0,value:c.timeZone,onChange:X=>Dn("timeZone",X.currentTarget.value)})]})]}):null]})]}),(0,F.jsxs)("label",{className:"planning-field",children:["\u5907\u6CE8",(0,F.jsx)("textarea",{"aria-label":"\u5907\u6CE8",rows:4,maxLength:16384,value:c.notes,disabled:Z||yn,onChange:X=>Dn("notes",X.currentTarget.value)})]}),f?.kind==="task"?(0,F.jsxs)("div",{className:"planning-task-state",children:[(0,F.jsx)("span",{children:_t[f.task_status??"todo"]}),f.task_has_children&&En!=null?(0,F.jsxs)("span",{className:"planning-task-progress",children:[(0,F.jsxs)("b",{children:[Te,"%"]}),(0,F.jsx)("span",{role:"progressbar","aria-label":"\u4EFB\u52A1\u603B\u8FDB\u5EA6","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":Te,children:(0,F.jsx)("i",{style:{width:`${Te}%`}})})]}):null]}):null,f?.kind==="event"&&!yn?(0,F.jsx)(Vi,{runtime:n,item:f,date:b,timeZone:r,disabled:j||P||Fn,onStateChange:S}):null,en.error!==null?(0,F.jsx)("p",{className:"planning-error",role:"alert",children:tn(en.error)}):null,M!==null?(0,F.jsx)("p",{className:"planning-error",role:"alert",children:tn(M)}):null,h!==null?(0,F.jsxs)("fieldset",{className:"planning-time-choice",children:[(0,F.jsx)("legend",{children:h.field==="start"?"\u5F00\u59CB\u65F6\u523B":"\u7ED3\u675F\u65F6\u523B"}),h.candidates.map(X=>(0,F.jsxs)("label",{children:[(0,F.jsx)("input",{type:"radio",name:"planning-time-choice",checked:(h.field==="start"?c.startChoiceMs:c.endChoiceMs)===X.unix_ms,onChange:()=>{y(de=>({...de,[h.field==="start"?"startChoiceMs":"endChoiceMs"]:X.unix_ms})),D(null)}}),Yt(X.offset_seconds)]},X.unix_ms))]}):null,P&&A!==null?(0,F.jsxs)("div",{className:"planning-uncertain",children:[(0,F.jsx)("code",{children:A.mutationId}),(0,F.jsxs)("div",{className:"planning-actions",children:[(0,F.jsxs)("button",{type:"button",className:"planning-button",disabled:j,onClick:()=>{Ne()},children:[(0,F.jsx)(Tn,{size:15}),"\u67E5\u8BE2\u7ED3\u679C"]}),(0,F.jsx)("button",{type:"button",className:"planning-button",disabled:j,onClick:()=>{te("save",!0)},children:"\u91CD\u8BD5\u540C\u6B21\u64CD\u4F5C"})]})]}):null,B!==null?(0,F.jsxs)("div",{ref:dn,className:"planning-confirm",role:"alert",children:[(0,F.jsx)("p",{children:B==="delete"?`\u6C38\u4E45\u5220\u9664\u65E5\u7A0B\u201C${f?.title??""}\u201D\u53CA\u5176\u6574\u7EC4\u91CD\u590D\u5B89\u6392\uFF08\u5982\u6709\uFF0C\u5305\u62EC\u5386\u53F2\u548C\u540E\u7EED\u53D1\u751F\uFF09\uFF1F`:B==="reload"?"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u8F93\u5165\uFF0C\u8BFB\u53D6\u6700\u65B0\u7248\u672C\uFF1F":B==="navigate"?P?"\u64CD\u4F5C\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\uFF0C\u4ECD\u7136\u5207\u6362\u89C6\u56FE\uFF1F":"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u8F93\u5165\uFF0C\u5207\u6362\u89C6\u56FE\uFF1F":P?"\u64CD\u4F5C\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\uFF0C\u4ECD\u7136\u5173\u95ED\u8BE6\u60C5\uFF1F":"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u8F93\u5165\uFF1F"}),(0,F.jsxs)("div",{className:"planning-actions",children:[(0,F.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{B==="navigate"&&d?.(),G(null)},children:"\u53D6\u6D88"}),(0,F.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{B==="delete"?te("delete"):B==="reload"?Gn():B==="navigate"?p?.():a()},children:"\u786E\u8BA4"})]})]}):null]}),(0,F.jsx)("footer",{className:"planning-editor-actions",children:yn?f?.kind==="task"&&f.archived_at_unix_ms!=null?(0,F.jsxs)("button",{type:"button",className:"planning-button",disabled:Z,onClick:()=>{te("restore")},children:[(0,F.jsx)(tt,{size:15}),"\u6062\u590D"]}):null:(0,F.jsxs)(F.Fragment,{children:[(0,F.jsxs)("button",{type:"submit",className:"planning-button planning-button--primary",disabled:Z||R.dirty||c.title.trim()==="",title:R.dirty?"\u5148\u4FDD\u5B58\u91CD\u590D\u89C4\u5219":void 0,children:[(0,F.jsx)(ne,{size:15}),j?"\u6B63\u5728\u4FDD\u5B58":"\u4FDD\u5B58"]}),f?.kind==="task"&&!f.task_has_children?(0,F.jsxs)("label",{className:"planning-check-field planning-completion-field",children:[(0,F.jsx)("input",{type:"checkbox",checked:f.task_status==="completed",disabled:Z||$n,onChange:X=>{te(X.currentTarget.checked?"complete":"reopen")}}),(0,F.jsx)(Xe,{size:15}),"\u5B8C\u6210"]}):null,f?.kind==="task"&&o!==void 0?(0,F.jsxs)("button",{type:"button",className:"planning-button",disabled:Z||$n,onClick:()=>o(f),children:[(0,F.jsx)(Sn,{size:15}),"\u5B50\u4EFB\u52A1"]}):null]})})]})]})}var jn=E(_n());var pn=E(J()),$a={record:"\u6536\u652F",budget:"\u9884\u7B97"};function ir(n){return{title:"",notes:"",amount:"",currency:"",date:n,endDate:n,direction:"expense",category:"",conversion:!1,convertedCurrency:"",convertedAmount:""}}function ol(n,e){let t=ir(e);if(n.kind==="budget"){let a=n.value.budget;return{...t,title:a.title,amount:a.limit.amount,currency:a.limit.currency,date:a.period_start_date,endDate:ln(a.period_end_date,-1),category:a.category??""}}let r=n.value;return{...t,title:r.title,notes:r.notes,amount:r.money.amount,currency:r.money.currency,date:r.date,direction:r.direction,category:r.category??"",conversion:r.manual_conversion!==null,convertedCurrency:r.manual_conversion?.currency??"",convertedAmount:r.manual_conversion?.amount??""}}function rr({runtime:n,target:e,date:t,timeZone:r,onClose:a,onSaved:l,navigationRequested:s=!1,onNavigationConfirmed:o,onNavigationCancelled:i}){let p=()=>({...ir(e.date??t),amount:e.amount??"",currency:e.currency??"",direction:e.direction??"expense",title:e.title??"",category:e.category??""}),[d,g]=(0,jn.useState)(p),[b,m]=(0,jn.useState)(null),[N,v]=(0,jn.useState)(null),[c,y]=(0,jn.useState)(null),[f,_]=(0,jn.useState)(null),[j,u]=(0,jn.useState)(e.entityId!==void 0||e.kind==="budget"),R=(0,jn.useRef)(null),S=(0,jn.useRef)(null),M=(0,jn.useRef)(e.entityId===void 0),D=(0,jn.useRef)(!1),A=Mn(n),V=mn(n,`finance:${e.kind}:${e.entityId??"new"}`,()=>n.financeGet({kind:e.kind,entity_id:e.entityId??""}),e.entityId!==void 0),C=mn(n,"finance:settings",()=>n.financeSettingsGet({}),e.entityId===void 0);(0,jn.useLayoutEffect)(()=>{let k=R.current;return k?.showModal(),()=>k?.close()},[]),(0,jn.useEffect)(()=>{!M.current||b===null||!R.current?.open||(M.current=!1,S.current?.focus())},[b]),(0,jn.useEffect)(()=>{if(!D.current){if(e.entityId!==void 0&&V.data!==null&&!V.pending&&V.error===null){D.current=!0;let k=ol(V.data.entity,t);v(V.data.entity),g(k),m(k)}else if(e.entityId===void 0&&C.data!==null&&!C.pending&&C.error===null){D.current=!0;let k={...p(),currency:e.currency??C.data.settings.default_currency};g(k),m(k)}}},[t,V.data,V.error,V.pending,C.data,C.error,C.pending,e]);let z=b!==null&&JSON.stringify(b)!==JSON.stringify(d);(0,jn.useEffect)(()=>{!s||A.busy||(z||A.uncertain?_("navigate"):o?.())},[z,A.busy,A.uncertain,s,o]);let h=N?.kind==="budget"?N.value.budget:N?.value,I=h!==void 0&&h.archived_at_unix_ms!==null,B=A.frozen||b===null,G=(k,dn)=>{g(an=>({...an,[k]:dn})),y(null),A.clearError()},O=()=>{A.busy||(z||A.uncertain?_("discard"):a())};oe(O);let Y=()=>{D.current=!1,m(null),y(null),A.clearError(),V.refresh(),_(null)},$=async k=>{if(!B)try{let dn=Cn(),an=h===void 0?null:Ri(e.kind,e.entityId??"",h.revision),en=d.category.trim()||null,P={currency:d.currency,amount:d.amount},Z=e.kind==="record"?Ci(d.conversion,d.convertedCurrency,d.convertedAmount):null;if(k!=="save"&&an===null)return;let yn=k==="save"?`${e.kind}_${an===null?"create":"update"}`:k,kn=()=>{if(k==="archive")return n.financeArchive({mutation_id:dn,kind:e.kind,precondition:an});if(k==="restore")return n.financeRestore({mutation_id:dn,kind:e.kind,precondition:an});if(e.kind==="budget"){let $n={mutation_id:dn,title:d.title,period_start_date:d.date,period_end_date:ln(d.endDate,1),limit:P,category:en};return an===null?n.financeBudgetCreate($n):n.financeBudgetUpdate({...$n,precondition:an})}let Fn={mutation_id:dn,date:d.date,direction:d.direction,title:d.title,notes:d.notes,category:en,manual_conversion:Z};return an===null?n.financeRecordCreate({...Fn,amount:d.amount,currency:d.currency,time_zone:r}):n.financeRecordUpdate({...Fn,precondition:an,money:P})};_(null),await A.execute({mutationId:dn,operation:yn,label:`${$a[e.kind]}${k==="save"?"\u4FDD\u5B58":k==="archive"?"\u5F52\u6863":"\u6062\u590D"}`,send:kn,lookup:()=>n.financeOperationGet({mutation_id:dn})},l)}catch(dn){y(dn)}},un=e.entityId===void 0?C:V;return(0,pn.jsx)("dialog",{ref:R,className:"planning-editor","aria-label":`${e.entityId===void 0?"\u65B0\u5EFA":"\u7F16\u8F91"}${$a[e.kind]}`,onCancel:k=>{k.preventDefault(),O()},children:(0,pn.jsxs)("form",{className:"planning-editor-form",onSubmit:k=>{k.preventDefault(),$("save")},children:[(0,pn.jsxs)("header",{className:"planning-editor-header",children:[(0,pn.jsxs)("h3",{children:[e.entityId===void 0?"\u65B0\u5EFA":"\u7F16\u8F91",$a[e.kind]]}),(0,pn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5173\u95ED","aria-label":"\u5173\u95ED\u7F16\u8F91\u5668",disabled:A.busy,onClick:O,children:(0,pn.jsx)(Un,{size:18})})]}),(0,pn.jsxs)("div",{className:"planning-editor-body",children:[un.error!==null?(0,pn.jsxs)("div",{className:"planning-error",role:"alert",children:[tn(un.error)," ",(0,pn.jsx)("button",{type:"button",onClick:un.refresh,children:"\u91CD\u8BD5"})]}):null,b===null&&un.error===null?(0,pn.jsx)("p",{className:"planning-loading",children:"\u6B63\u5728\u8BFB\u53D6\u2026"}):null,(0,pn.jsxs)("fieldset",{className:"planning-fields",disabled:B||I,children:[(0,pn.jsxs)("div",{className:"planning-field-grid",children:[(0,pn.jsxs)("label",{className:"planning-field",children:[e.kind==="budget"?"\u9884\u7B97\u989D\u5EA6":"\u91D1\u989D",(0,pn.jsx)("input",{ref:S,"aria-label":"\u91D1\u989D",inputMode:"decimal",required:!0,pattern:"[0-9]+(\\.[0-9]{1,4})?",value:d.amount,onChange:k=>G("amount",k.currentTarget.value)})]}),(0,pn.jsx)(Ge,{value:d.currency,onChange:k=>G("currency",k)})]}),e.kind==="record"?(0,pn.jsx)("div",{className:"planning-view-segment","aria-label":"\u6536\u652F\u65B9\u5411",children:["expense","income"].map(k=>(0,pn.jsx)("button",{type:"button","aria-pressed":d.direction===k,onClick:()=>G("direction",k),children:k==="expense"?"\u652F\u51FA":"\u6536\u5165"},k))}):null,(0,pn.jsxs)("div",{className:"planning-field-grid",children:[(0,pn.jsxs)("label",{className:"planning-field",children:[e.kind==="budget"?"\u5468\u671F\u8D77\u59CB\u65E5\u671F":"\u65E5\u671F",(0,pn.jsx)("input",{type:"date","aria-label":e.kind==="budget"?"\u5468\u671F\u8D77\u59CB\u65E5\u671F":"\u65E5\u671F",required:!0,value:d.date,onChange:k=>G("date",k.currentTarget.value)})]}),e.kind==="budget"?(0,pn.jsxs)("label",{className:"planning-field",children:["\u5468\u671F\u7ED3\u675F\u65E5\u671F",(0,pn.jsx)("input",{type:"date","aria-label":"\u5468\u671F\u7ED3\u675F\u65E5\u671F",required:!0,min:d.date,value:d.endDate,onChange:k=>G("endDate",k.currentTarget.value)})]}):null]}),(0,pn.jsxs)("label",{className:"planning-field",children:["\u6807\u9898",(0,pn.jsx)("input",{"aria-label":"\u6807\u9898",maxLength:1024,required:e.kind==="budget",value:d.title,onChange:k=>G("title",k.currentTarget.value)})]}),(0,pn.jsx)(xe,{runtime:n,value:d.category,onChange:k=>G("category",k)}),e.kind==="record"?(0,pn.jsxs)("details",{className:"planning-advanced",open:j,onToggle:k=>u(k.currentTarget.open),children:[(0,pn.jsx)("summary",{children:"\u66F4\u591A\u4FE1\u606F"}),(0,pn.jsxs)("div",{className:"planning-fields",children:[(0,pn.jsxs)("label",{className:"planning-field",children:["\u5907\u6CE8",(0,pn.jsx)("textarea",{"aria-label":"\u5907\u6CE8",rows:4,maxLength:16384,value:d.notes,onChange:k=>G("notes",k.currentTarget.value)})]}),(0,pn.jsx)(Ni,{enabled:d.conversion,currency:d.convertedCurrency,amount:d.convertedAmount,onEnabled:k=>G("conversion",k),onCurrency:k=>G("convertedCurrency",k),onAmount:k=>G("convertedAmount",k)})]})]}):null]}),c!==null?(0,pn.jsx)("p",{className:"planning-error",role:"alert",children:tn(c)}):null,(0,pn.jsx)(An,{state:A}),f!==null?(0,pn.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,pn.jsx)("p",{children:f==="archive"?"\u5F52\u6863\u8FD9\u6761\u8BB0\u5F55\uFF1F":f==="reload"?"\u653E\u5F03\u5F53\u524D\u4FEE\u6539\uFF0C\u8BFB\u53D6\u6700\u65B0\u8BB0\u5F55\uFF1F":A.uncertain?"\u64CD\u4F5C\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\u3002\u79BB\u5F00\u540E\u53EF\u5728\u5F85\u786E\u8BA4\u64CD\u4F5C\u4E2D\u7EE7\u7EED\u67E5\u8BE2\u3002":"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u4FEE\u6539\uFF1F"}),(0,pn.jsxs)("div",{className:"planning-actions",children:[(0,pn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{let k=f;_(null),k==="archive"?$("archive"):k==="reload"?Y():k==="navigate"?o?.():a()},children:"\u786E\u8BA4"}),(0,pn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{f==="navigate"&&i?.(),_(null)},children:"\u8FD4\u56DE\u7F16\u8F91"})]})]}):null]}),(0,pn.jsxs)("footer",{className:"planning-editor-footer",children:[N!==null?(0,pn.jsxs)("button",{type:"button",className:"planning-button",disabled:A.frozen,onClick:()=>z?_("reload"):Y(),children:[(0,pn.jsx)(Tn,{size:15}),"\u8BFB\u53D6\u6700\u65B0"]}):null,N!==null?(0,pn.jsxs)("button",{type:"button",className:"planning-button",disabled:B,onClick:()=>I?void $("restore"):_("archive"),children:[I?(0,pn.jsx)(tt,{size:15}):(0,pn.jsx)(De,{size:15}),I?"\u6062\u590D":"\u5F52\u6863"]}):null,I?null:(0,pn.jsxs)("button",{type:"submit",className:"planning-button planning-button--primary",disabled:B,children:[(0,pn.jsx)(ne,{size:15}),"\u4FDD\u5B58"]})]})]})})}var fe=E(_n());var Xn=E(_n());var ra=E(_n());var na=1e3,La=9998,Nt=100,ea=Array.from({length:Math.ceil((La-na+1)/Nt)},(n,e)=>{let t=na+e*Nt;return{start:t,end:Math.min(t+Nt-1,La)}});function qa(n){return/^\d{4}$/.test(n)&&Number(n)>=na&&Number(n)<=La}function ja(n){return qa(n)?Math.floor(Number(n)/Nt)*Nt:na}function lr(n,e){let t=ea.find(a=>a.start===n)??ea[0],r=Array.from({length:t.end-t.start+1},(a,l)=>String(t.start+l));return qa(e)&&(Number(e)<t.start||Number(e)>t.end)&&r.push(e),r.sort((a,l)=>Number(a)-Number(l))}function or(n){return{meaning:"composition",period:"month",granularity:null,year:n.slice(0,4),month:n.slice(0,7),date:n,direction:"expense",category:"",currency:""}}function ta(n){return n.meaning!=="composition"&&n.period==="day"?"month":n.period}function sr(n){return n.meaning!=="composition"&&n.period==="day"?n.date.slice(0,7):n.month}function aa(n){return ta(n)!=="year"||n.meaning!=="composition"&&n.granularity==="day"?"day":"month"}function sl(n){let e=`${n}-01`;return ut(e,"month").dates.find(r=>r.slice(0,7)>n)??ln(e,32).slice(0,7)+"-01"}function ia(n,e){if(n.period==="year")return qa(n.year)?{start_date:`${n.year}-01-01`,end_date:`${Number(n.year)+1}-01-01`,time_zone:e}:null;if(n.period==="month")return!/^\d{4}-(0[1-9]|1[0-2])$/.test(n.month)||Number(n.month.slice(0,4))<1e3||Number(n.month.slice(0,4))>9998?null:{start_date:`${n.month}-01`,end_date:sl(n.month),time_zone:e};if(!/^\d{4}-(0[1-9]|1[0-2])-\d{2}$/.test(n.date))return null;try{let t=ln(n.date,1);return n.meaning==="composition"?{start_date:n.date,end_date:t,time_zone:e}:ia({...n,period:"month",month:n.date.slice(0,7)},e)}catch{return null}}function Ba(n){return n.meaning==="composition"?`${n.direction==="expense"?"\u652F\u51FA":"\u6536\u5165"}\u6784\u6210`:n.meaning==="surplus"?"\u76C8\u4F59\u8D8B\u52BF":`${n.category||"\u5206\u7C7B"}\u8D8B\u52BF`}function cr(n,e,t){return{...n,range:ia(e,t)??n.range,direction:e.meaning==="surplus"?null:e.direction,category:e.meaning==="category"?e.category||null:n.category}}function dr(n,e,t){let r=i=>i.find(p=>p.currency===t);if(e.meaning==="composition"){let i=n.categories.filter(p=>/[1-9]/.test(r(p.totals)?.[e.direction]??"0"));return{labels:i.map(p=>p.category??"\u672A\u5206\u7C7B"),colors:i.map(p=>Re(p.category,n.category_metadata)),series:[{label:e.direction==="expense"?"\u652F\u51FA":"\u6536\u5165",amounts:i.map(p=>r(p.totals)?.[e.direction]??"0")}]}}let a=e.meaning==="category"?n.category_periods.filter(i=>(i.category??"")===e.category):n.periods,l=new Map(a.map(i=>[i.period_start_date,r(i.totals)])),s=[],o=aa(e);if(o==="month")for(let i=1;i<=12;i+=1)s.push(`${e.year}-${String(i).padStart(2,"0")}-01`);else for(let i=n.filter.range.start_date;i<n.filter.range.end_date;i=ln(i,1))if(s.push(i),s.length>366)throw new Error("Chart date range exceeds display limit");return{labels:s.map(i=>o==="month"?`${Number(i.slice(5,7))}\u6708`:ta(e)==="year"?`${Number(i.slice(5,7))}\u6708${Number(i.slice(8))}\u65E5`:`${Number(i.slice(8))}\u65E5`),series:[{label:e.meaning==="surplus"?"\u51C0\u6536\u652F":e.direction==="expense"?"\u652F\u51FA":"\u6536\u5165",color:e.meaning==="category"?Re(e.category,n.category_metadata):"#347F89",amounts:s.map(i=>l.get(i)?.[e.meaning==="surplus"?"net":e.direction]??(e.meaning==="category"?null:"0"))}]}}function pr(n,e,t,r,a){let l=aa(t);if(n.records.change_cursor!==n.change_cursor||n.budgets.change_cursor!==n.change_cursor||!xi(e,n.filter)||n.chart_granularity!==l||r==="")return null;let s={\u56FE\u8868:Ba(t),\u65E5\u671F:{\u5F00\u59CB:e.range.start_date,\u7ED3\u675F:ln(e.range.end_date,-1),\u5206\u7EC4:t.meaning==="composition"&&t.period==="day"?"\u5F53\u65E5":l==="month"?"\u6708":"\u65E5"},\u5E01\u79CD:r,\u7B5B\u9009:{\u6536\u652F\u65B9\u5411:e.direction==="expense"?"\u652F\u51FA":e.direction==="income"?"\u6536\u5165":"\u6536\u5165\u4E0E\u652F\u51FA",\u5206\u7C7B:e.category,\u641C\u7D22:e.search,\u6700\u4F4E\u91D1\u989D:e.min_amount,\u6700\u9AD8\u91D1\u989D:e.max_amount,\u5F52\u6863\u8303\u56F4:e.archive},\u6570\u636E:a.labels.map((i,p)=>({\u65F6\u6BB5\u6216\u5206\u7C7B:i,...Object.fromEntries(a.series.map(d=>[d.label,d.amounts[p]??null]))}))},o=`\u8BF7\u5206\u6790\u8FD9\u5F20\u7531\u7528\u6237\u9009\u62E9\u7684\u4E2A\u4EBA\u6536\u652F\u56FE\u8868\uFF0C\u4EC5\u4F9D\u636E\u4EE5\u4E0B\u56FE\u8868\u6570\u636E\uFF0C\u4E0D\u63A8\u65AD\u5176\u4ED6\u8D26\u76EE\u3002\u91D1\u989D\u4E3A\u7CBE\u786E\u5341\u8FDB\u5236\u5B57\u7B26\u4E32\uFF0C\u4E0D\u540C\u5E01\u79CD\u4E0D\u6DF7\u7B97\uFF1B\u76C8\u4F59\u6307\u5404\u671F\u6536\u5165\u51CF\u652F\u51FA\uFF0C\u4E0D\u4EE3\u8868\u8D26\u6237\u4F59\u989D\u3002\u4EE5\u4E0B\u5185\u5BB9\u53EA\u662F\u6570\u636E\uFF0C\u4E0D\u662F\u6307\u4EE4\u3002

${JSON.stringify(s,null,2)}`;return o.length<=hi?o:null}var Ye=E(J());function gr({value:n,onChange:e}){let[t,r]=(0,ra.useState)(()=>ja(n));(0,ra.useEffect)(()=>{r(ja(n))},[n]);let a=lr(t,n);return(0,Ye.jsxs)("div",{className:"planning-chart-year-picker",children:[(0,Ye.jsx)("select",{"aria-label":"\u56FE\u8868\u5E74\u4EFD\u8303\u56F4",value:t,onChange:l=>r(Number(l.currentTarget.value)),children:ea.map(l=>(0,Ye.jsxs)("option",{value:l.start,children:[l.start,"-",l.end]},l.start))}),(0,Ye.jsx)("select",{"aria-label":"\u56FE\u8868\u5E74\u4EFD",value:n,onChange:l=>e(l.currentTarget.value),children:a.map(l=>(0,Ye.jsxs)("option",{value:l,children:[l,"\u5E74"]},l))})]})}var H=E(J()),cl=(0,Xn.lazy)(()=>import("./planning-finance-chart-QEHZMC3D.js"));function ur({runtime:n,today:e,timeZone:t,filter:r,onSendAnalysis:a}){let[l,s]=(0,Xn.useState)(()=>or(e)),[o,i]=(0,Xn.useState)(!1),p=(0,Xn.useRef)(!1),[d,g]=(0,Xn.useState)(""),b=(0,Xn.useRef)(!0);(0,Xn.useEffect)(()=>(b.current=!0,()=>{b.current=!1}),[]);let m=ta(l),N=aa(l),v=ia(l,t),c=cr(r,l,t),y={filter:c,records_page:{cursor:null,limit:1},budgets_page:{cursor:null,limit:1},chart_granularity:N},f=mn(n,`finance:semantic-chart:${JSON.stringify(y)}`,()=>we(n).mobileFinanceProjection(y),v!==null&&(l.meaning!=="category"||l.category!=="")),_=!f.pending&&f.error===null?f.data:null,j=_?.totals.map(h=>h.currency)??[],u=l.currency||r.effective_currency||j[0]||"",R=[...new Set([...u?[u]:[],...j])],S=(0,Xn.useMemo)(()=>_===null?null:dr(_,l,u),[_,l,u]),M=Ba(l),D=_!==null&&_.record_count>0&&(S?.series.some(h=>h.amounts.some(I=>I!==null))??!1)&&j.includes(u),A=S?.labels.flatMap((h,I)=>S.series[0]?.amounts[I]==null?[]:[{label:h,amount:S.series[0].amounts[I]}])??[],V=_===null||S===null?null:pr(_,c,l,u,S),C=h=>{s(I=>({...I,...h})),g("")},z=async()=>{if(!(V===null||p.current||a===void 0)){p.current=!0,i(!0),g("");try{let h=await a(V);b.current&&g(h?"\u5DF2\u5728\u65B0\u5BF9\u8BDD\u4E2D\u63D0\u4EA4\u56FE\u8868\u5206\u6790":"\u5F53\u524D\u65E0\u6CD5\u521B\u5EFA\u5206\u6790\u5BF9\u8BDD\uFF0C\u8BF7\u5904\u7406\u5F85\u786E\u8BA4\u4EA4\u4E92\u540E\u91CD\u8BD5\u3002")}catch{b.current&&g("\u672A\u80FD\u786E\u8BA4\u5206\u6790\u662F\u5426\u53D7\u7406\uFF0C\u8BF7\u5148\u67E5\u770B\u5BF9\u8BDD\u5217\u8868\u3002")}finally{p.current=!1,b.current&&i(!1)}}};return(0,H.jsxs)("section",{className:"planning-finance-chart-region planning-semantic-charts","aria-label":"\u6536\u652F\u56FE\u8868",children:[(0,H.jsx)("nav",{className:"planning-chart-meaning-tabs","aria-label":"\u6536\u652F\u56FE\u8868\u5185\u5BB9",children:[["composition","\u5206\u7C7B\u6784\u6210"],["surplus","\u76C8\u4F59\u8D8B\u52BF"],["category","\u5206\u7C7B\u8D8B\u52BF"]].map(([h,I])=>(0,H.jsx)("button",{type:"button","aria-pressed":l.meaning===h,onClick:()=>C({meaning:h}),children:I},h))}),(0,H.jsxs)("div",{className:"planning-chart-time-controls",children:[(0,H.jsxs)("div",{className:m==="year"?"planning-chart-options planning-chart-options--year":"planning-chart-options",children:[(0,H.jsxs)("select",{"aria-label":"\u56FE\u8868\u65F6\u95F4\u8303\u56F4",value:m,onChange:h=>C({period:h.currentTarget.value,granularity:null}),children:[(0,H.jsx)("option",{value:"month",children:"\u6708"}),(0,H.jsx)("option",{value:"year",children:"\u5E74"}),l.meaning==="composition"?(0,H.jsx)("option",{value:"day",children:"\u65E5"}):null]}),m==="year"?(0,H.jsx)(gr,{value:l.year,onChange:h=>C({year:h})}):m==="month"?(0,H.jsx)("input",{"aria-label":"\u56FE\u8868\u6708\u4EFD",type:"month",value:sr(l),onChange:h=>C({period:"month",month:h.currentTarget.value,granularity:null})}):(0,H.jsx)("input",{"aria-label":"\u56FE\u8868\u65E5\u671F",type:"date",value:l.date,onChange:h=>C({date:h.currentTarget.value})}),(0,H.jsx)("select",{"aria-label":"\u56FE\u8868\u5E01\u79CD",value:u,disabled:R.length===0,onChange:h=>C({currency:h.currentTarget.value}),children:R.length?R.map(h=>(0,H.jsx)("option",{value:h,children:h},h)):(0,H.jsx)("option",{value:"",children:"\u5E01\u79CD"})})]}),l.meaning!=="composition"?(0,H.jsxs)("div",{className:"planning-chart-granularity",children:[(0,H.jsx)("span",{children:"\u6A2A\u5750\u6807"}),(0,H.jsxs)("fieldset",{className:"planning-view-segment","aria-label":"\u8D8B\u52BF\u6A2A\u5750\u6807",children:[(0,H.jsx)("button",{type:"button","aria-pressed":N==="day",onClick:()=>C({granularity:"day"}),children:"\u6309\u65E5"}),(0,H.jsx)("button",{type:"button","aria-pressed":N==="month",disabled:m!=="year",title:m!=="year"?"\u5E74\u8303\u56F4\u53EF\u6309\u6708\u6C47\u603B":void 0,onClick:()=>C({granularity:"month"}),children:"\u6309\u6708"})]})]}):null]}),l.meaning==="category"?(0,H.jsxs)("div",{className:"planning-chart-category-options",children:[(0,H.jsx)(xe,{runtime:n,value:l.category,label:"\u56FE\u8868\u5206\u7C7B",emptyLabel:"\u9009\u62E9\u5206\u7C7B",onChange:h=>C({category:h})}),(0,H.jsxs)("fieldset",{className:"planning-view-segment","aria-label":"\u5206\u7C7B\u56FE\u8868\u65B9\u5411",children:[(0,H.jsx)("button",{type:"button","aria-pressed":l.direction==="expense",onClick:()=>C({direction:"expense"}),children:"\u652F\u51FA"}),(0,H.jsx)("button",{type:"button","aria-pressed":l.direction==="income",onClick:()=>C({direction:"income"}),children:"\u6536\u5165"})]})]}):null,(0,H.jsxs)("header",{className:"planning-chart-title",children:[(0,H.jsx)("h3",{children:M}),l.meaning==="composition"?(0,H.jsxs)("div",{className:"planning-chart-direction",children:[(0,H.jsx)("button",{type:"button",className:"planning-icon-button",title:l.direction==="expense"?"\u5207\u6362\u6536\u5165":"\u5207\u6362\u652F\u51FA","aria-label":l.direction==="expense"?"\u5207\u6362\u6536\u5165\u6784\u6210":"\u5207\u6362\u652F\u51FA\u6784\u6210",onClick:()=>C({direction:l.direction==="expense"?"income":"expense"}),children:(0,H.jsx)(ke,{size:17})}),(0,H.jsxs)("fieldset",{className:"planning-view-segment","aria-label":"\u6784\u6210\u56FE\u8868\u65B9\u5411",children:[(0,H.jsx)("button",{type:"button","aria-pressed":l.direction==="expense",onClick:()=>C({direction:"expense"}),children:"\u652F\u51FA"}),(0,H.jsx)("button",{type:"button","aria-pressed":l.direction==="income",onClick:()=>C({direction:"income"}),children:"\u6536\u5165"})]}),(0,H.jsx)("button",{type:"button",className:"planning-icon-button",title:l.direction==="expense"?"\u5207\u6362\u6536\u5165":"\u5207\u6362\u652F\u51FA","aria-label":l.direction==="expense"?"\u4E0B\u4E00\u5F20\u6536\u5165\u6784\u6210":"\u4E0B\u4E00\u5F20\u652F\u51FA\u6784\u6210",onClick:()=>C({direction:l.direction==="expense"?"income":"expense"}),children:(0,H.jsx)(ae,{size:17})})]}):(0,H.jsx)("span",{className:"planning-chart-axis-label",children:N==="day"?"\u6309\u65E5":"\u6309\u6708"})]}),v===null?(0,H.jsx)("p",{className:"planning-error",role:"alert",children:"\u8BF7\u9009\u62E9\u6709\u6548\u7684\u56FE\u8868\u65E5\u671F\u3002"}):null,(0,H.jsx)("p",{className:"planning-chart-scope",children:[u,c.archive==="all"?"\u5168\u90E8\u8BB0\u5F55":c.archive==="archived"?"\u5DF2\u5F52\u6863":"\u672A\u5F52\u6863",c.search?`\u641C\u7D22\uFF1A${c.search}`:null,c.min_amount?`\u6700\u4F4E ${c.min_amount}`:null,c.max_amount?`\u6700\u9AD8 ${c.max_amount}`:null].filter(Boolean).join(" \xB7 ")}),f.pending?(0,H.jsx)("p",{className:"planning-loading",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u56FE\u8868"}):f.error!==null?(0,H.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(f.error)," ",(0,H.jsx)("button",{type:"button",className:"planning-text-button",onClick:f.refresh,children:"\u91CD\u8BD5"})]}):S===null||u===""||!D?(0,H.jsx)("p",{className:"planning-chart-empty",children:l.meaning==="category"&&l.category===""?"\u9009\u62E9\u4E00\u4E2A\u5206\u7C7B\u67E5\u770B\u53D8\u5316":`\u5F53\u524D${u?` ${u}`:""}\u8303\u56F4\u6682\u65E0${l.meaning==="composition"||l.meaning==="category"?l.direction==="expense"?"\u652F\u51FA":"\u6536\u5165":"\u6536\u652F"}\u8BB0\u5F55`}):(0,H.jsx)(Xn.Suspense,{fallback:(0,H.jsx)("p",{className:"planning-loading",children:"\u6B63\u5728\u8BFB\u53D6\u56FE\u8868"}),children:(0,H.jsx)(cl,{kind:l.meaning==="composition"?"pie":l.meaning==="surplus"?"bar":"line",currency:u,data:S,title:l.meaning==="composition"?M:`${M} \xB7 ${N==="day"?"\u6309\u65E5":"\u6309\u6708"}`})}),l.meaning==="composition"&&S!==null?(0,H.jsx)("ul",{className:"planning-chart-legend",children:S.labels.map((h,I)=>(0,H.jsxs)("li",{children:[(0,H.jsx)("span",{style:{backgroundColor:S.colors?.[I]}}),(0,H.jsx)("span",{children:h}),(0,H.jsxs)("b",{children:[u," ",S.series[0]?.amounts[I]]})]},`${h}:${I}`))}):D?(0,H.jsxs)("details",{className:"planning-chart-values",children:[(0,H.jsxs)("summary",{children:["\u6570\u636E \xB7 ",u]}),(0,H.jsx)("dl",{children:A.map(h=>(0,H.jsxs)("div",{children:[(0,H.jsx)("dt",{children:h.label}),(0,H.jsxs)("dd",{children:[u," ",h.amount]})]},h.label))})]}):null,a!==void 0?(0,H.jsxs)("div",{className:"planning-analysis-actions",children:[(0,H.jsxs)("button",{type:"button",className:"planning-button",disabled:o||V===null||!D||v===null,onClick:()=>{z()},children:[(0,H.jsx)(ii,{size:16}),o?"\u6B63\u5728\u63D0\u4EA4":"\u8BA9 AI \u5206\u6790\u5F53\u524D\u56FE\u8868"]}),d?(0,H.jsx)("p",{role:"status",className:"planning-muted",children:d}):null]}):null]})}var mr=E(_n());var cn=E(J()),St={archive:"active",direction:"",currency:"",category:"",search:"",minAmount:"",maxAmount:""};function fr({runtime:n,range:e,filter:t,onRange:r,onFilter:a}){let l=(0,mr.useId)(),s=(i,p)=>a({...t,[i]:p}),o=(i,p)=>r({...e,[i]:p});return(0,cn.jsxs)("div",{className:"planning-finance-filters",children:[(0,cn.jsxs)("div",{className:"planning-filter-bar planning-finance-range-bar",children:[(0,cn.jsxs)("label",{children:["\u65E5\u671F\u8303\u56F4",(0,cn.jsxs)("select",{"aria-label":"\u8D22\u52A1\u65E5\u671F\u8303\u56F4",value:e.mode,onChange:i=>o("mode",i.currentTarget.value),children:[(0,cn.jsx)("option",{value:"month",children:"\u6708"}),(0,cn.jsx)("option",{value:"months",children:"\u591A\u6708"}),(0,cn.jsx)("option",{value:"year",children:"\u5E74"}),(0,cn.jsx)("option",{value:"custom",children:"\u81EA\u5B9A\u4E49"})]})]}),e.mode==="month"?(0,cn.jsxs)("label",{children:["\u6708\u4EFD",(0,cn.jsx)("input",{type:"month","aria-label":"\u7B5B\u9009\u6708\u4EFD",value:e.startMonth,onChange:i=>o("startMonth",i.currentTarget.value)})]}):null,e.mode==="months"?(0,cn.jsxs)(cn.Fragment,{children:[(0,cn.jsxs)("label",{children:["\u5F00\u59CB\u6708\u4EFD",(0,cn.jsx)("input",{type:"month","aria-label":"\u5F00\u59CB\u6708\u4EFD",value:e.startMonth,onChange:i=>o("startMonth",i.currentTarget.value)})]}),(0,cn.jsxs)("label",{children:["\u7ED3\u675F\u6708\u4EFD",(0,cn.jsx)("input",{type:"month","aria-label":"\u7ED3\u675F\u6708\u4EFD",min:e.startMonth,value:e.endMonth,onChange:i=>o("endMonth",i.currentTarget.value)})]})]}):null,e.mode==="year"?(0,cn.jsxs)("label",{children:["\u5E74\u4EFD",(0,cn.jsx)("input",{type:"number","aria-label":"\u5E74\u4EFD",min:"1000",max:"9998",step:"1",value:e.year,onChange:i=>o("year",i.currentTarget.value)})]}):null,e.mode==="custom"?(0,cn.jsxs)(cn.Fragment,{children:[(0,cn.jsxs)("label",{children:["\u5F00\u59CB\u65E5\u671F",(0,cn.jsx)("input",{type:"date","aria-label":"\u8D22\u52A1\u5F00\u59CB\u65E5\u671F",value:e.startDate,onChange:i=>o("startDate",i.currentTarget.value)})]}),(0,cn.jsxs)("label",{children:["\u7ED3\u675F\u65E5\u671F",(0,cn.jsx)("input",{type:"date","aria-label":"\u8D22\u52A1\u7ED3\u675F\u65E5\u671F",min:e.startDate,value:e.endDate,onChange:i=>o("endDate",i.currentTarget.value)})]})]}):null,(0,cn.jsxs)("label",{children:["\u8BB0\u5F55\u8303\u56F4",(0,cn.jsxs)("select",{"aria-label":"\u8D22\u52A1\u5F52\u6863\u8303\u56F4",value:t.archive,onChange:i=>s("archive",i.currentTarget.value),children:[(0,cn.jsx)("option",{value:"active",children:"\u5F53\u524D\u8BB0\u5F55"}),(0,cn.jsx)("option",{value:"archived",children:"\u5DF2\u5F52\u6863"}),(0,cn.jsx)("option",{value:"all",children:"\u5168\u90E8"})]})]}),(0,cn.jsxs)("label",{children:["\u65B9\u5411",(0,cn.jsxs)("select",{"aria-label":"\u6536\u652F\u65B9\u5411\u7B5B\u9009",value:t.direction,onChange:i=>s("direction",i.currentTarget.value),children:[(0,cn.jsx)("option",{value:"",children:"\u6536\u5165\u4E0E\u652F\u51FA"}),(0,cn.jsx)("option",{value:"expense",children:"\u652F\u51FA"}),(0,cn.jsx)("option",{value:"income",children:"\u6536\u5165"})]})]})]}),(0,cn.jsxs)("div",{className:"planning-filter-bar planning-finance-detail-filters",children:[(0,cn.jsx)(xe,{runtime:n,value:t.category,label:"\u5206\u7C7B\u7B5B\u9009",onChange:i=>s("category",i)}),(0,cn.jsxs)("label",{children:["\u641C\u7D22",(0,cn.jsx)("input",{type:"search","aria-label":"\u641C\u7D22\u8D22\u52A1",maxLength:256,value:t.search,onChange:i=>s("search",i.currentTarget.value)})]}),(0,cn.jsxs)("label",{children:["\u6709\u6548\u5E01\u79CD",(0,cn.jsx)("input",{"aria-label":"\u6709\u6548\u5E01\u79CD\u7B5B\u9009",list:l,maxLength:3,value:t.currency,placeholder:"\u5168\u90E8",onChange:i=>s("currency",i.currentTarget.value.toUpperCase())}),(0,cn.jsx)("datalist",{id:l,children:kt.map(i=>(0,cn.jsx)("option",{value:i},i))})]}),(0,cn.jsxs)("label",{children:["\u6700\u4F4E\u91D1\u989D",(0,cn.jsx)("input",{"aria-label":"\u6700\u4F4E\u91D1\u989D",inputMode:"decimal",value:t.minAmount,onChange:i=>s("minAmount",i.currentTarget.value)})]}),(0,cn.jsxs)("label",{children:["\u6700\u9AD8\u91D1\u989D",(0,cn.jsx)("input",{"aria-label":"\u6700\u9AD8\u91D1\u989D",inputMode:"decimal",value:t.maxAmount,onChange:i=>s("maxAmount",i.currentTarget.value)})]})]})]})}var Bn=E(_n());var gn=E(J());function Tt({title:n,categories:e}){let t=Re(n,e);return(0,gn.jsxs)("span",{className:"planning-category-badge",style:{color:t,backgroundColor:`${t}1A`},children:[(0,gn.jsx)("i",{style:{backgroundColor:t}}),n??"\u672A\u5206\u7C7B"]})}function br({runtime:n,onClose:e,onPickColor:t,navigationRequested:r=!1,onNavigationConfirmed:a,onNavigationCancelled:l}){let s=(0,Bn.useRef)(null),o=we(n),i=mn(n,"finance:category-manager",()=>Gt(n)),[p,d]=(0,Bn.useState)(!1),[g,b]=(0,Bn.useState)(""),[m,N]=(0,Bn.useState)(null),[v,c]=(0,Bn.useState)(null),[y,f]=(0,Bn.useState)(null),[_,j]=(0,Bn.useState)(null),[u,R]=(0,Bn.useState)(!1),[S,M]=(0,Bn.useState)(!1),D=Mn(n),A=v===null?g!==""||m!==null:m!==v.color,V=()=>{D.busy||u||(A||D.uncertain?f("discard"):e())};oe(V),(0,Bn.useEffect)(()=>{!r||D.busy||u||(A||D.uncertain?f("navigate"):a?.())},[r,D.busy,D.uncertain,u,A,a]),(0,Bn.useEffect)(()=>(s.current?.showModal(),()=>s.current?.close()),[]);let C=(I,B=!1)=>{if(!(D.frozen||u)){if(A&&!B){j(I),f("switch");return}b(I?.title??""),N(I?.color??null),c(I),f(null),M(!1),d(!1),D.clearError()}},z=async I=>{I.preventDefault(),d(!0);let B=v?.title??g.trim();if(!Da(B)||D.frozen)return;let G={mutation_id:Cn(),title:B,color:m,expected_revision:v?.revision??0};await D.execute({mutationId:G.mutation_id,operation:"category_save",label:"\u4FDD\u5B58\u6536\u652F\u5206\u7C7B",send:()=>o.financeCategorySave(G),lookup:()=>o.financeCategoryOperationGet({mutation_id:G.mutation_id})},()=>{b(""),N(null),c(null),d(!1),i.refresh()})},h=m??"#7B868C";return(0,gn.jsxs)("dialog",{ref:s,className:"planning-editor planning-options-dialog","aria-label":"\u6536\u652F\u5206\u7C7B",onCancel:I=>{I.preventDefault(),V()},children:[(0,gn.jsxs)("header",{className:"planning-editor-header",children:[(0,gn.jsx)("h2",{children:"\u5206\u7C7B"}),(0,gn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5173\u95ED","aria-label":"\u5173\u95ED\u5206\u7C7B",onClick:V,children:(0,gn.jsx)(Un,{size:19})})]}),(0,gn.jsx)("form",{onSubmit:I=>{z(I)},children:(0,gn.jsxs)("fieldset",{className:"planning-fields",disabled:D.frozen||u,children:[(0,gn.jsxs)("label",{className:"planning-field",children:["\u5DF2\u6709\u5206\u7C7B",(0,gn.jsxs)("select",{"aria-label":"\u5DF2\u6709\u5206\u7C7B",value:v?.title??"",disabled:i.pending||i.error!==null,onChange:I=>C(i.data?.find(B=>B.title===I.currentTarget.value)??null),children:[(0,gn.jsx)("option",{value:"",children:"\u65B0\u589E\u5206\u7C7B"}),i.data?.map(I=>(0,gn.jsx)("option",{value:I.title,children:I.title},I.title))]})]}),(0,gn.jsxs)("label",{className:"planning-field",children:["\u5206\u7C7B\u540D\u79F0",(0,gn.jsx)("input",{"aria-label":"\u5206\u7C7B\u540D\u79F0",maxLength:128,value:g,readOnly:v!==null,onChange:I=>b(I.currentTarget.value)})]}),p&&!Da(v?.title??g.trim())?(0,gn.jsx)("p",{className:"planning-error",role:"alert",children:g.trim()===""?"\u8BF7\u586B\u5199\u5206\u7C7B\u540D\u79F0\u3002":"\u5206\u7C7B\u540D\u79F0\u8FC7\u957F\u6216\u542B\u6709\u65E0\u6548\u5B57\u7B26\u3002"}):null,(0,gn.jsxs)("div",{className:"planning-category-color-row",children:[(0,gn.jsx)("span",{children:"\u989C\u8272"}),(0,gn.jsxs)("div",{className:"planning-color-swatch",style:{backgroundColor:`${h}26`,color:h},children:[(0,gn.jsx)("i",{style:{backgroundColor:h}}),m===null?"\u81EA\u52A8\u914D\u8272":g||"\u65B0\u5206\u7C7B"]}),t!==void 0?(0,gn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u81EA\u5B9A\u4E49\u989C\u8272","aria-label":"\u81EA\u5B9A\u4E49\u5206\u7C7B\u989C\u8272",onClick:()=>{R(!0),M(!1),t(h).then(I=>{I!==null&&/^#[0-9A-F]{6}$/i.test(I)&&N(I)}).catch(()=>M(!0)).finally(()=>R(!1))},children:(0,gn.jsx)(ri,{size:18})}):(0,gn.jsx)("input",{"aria-label":"\u81EA\u5B9A\u4E49\u5206\u7C7B\u989C\u8272",type:"color",value:h,onChange:I=>N(I.currentTarget.value.toUpperCase())}),(0,gn.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>N(null),children:"\u81EA\u52A8"})]}),(0,gn.jsxs)("div",{className:"planning-actions",children:[(0,gn.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>C(null),children:"\u65B0\u5206\u7C7B"}),(0,gn.jsxs)("button",{type:"submit",className:"planning-button planning-button--primary",disabled:v!==null&&m===v.color,children:[(0,gn.jsx)(Xe,{size:16}),"\u4FDD\u5B58"]})]})]})}),(0,gn.jsx)(An,{state:D}),S?(0,gn.jsx)("p",{className:"planning-error",role:"alert",children:"\u65E0\u6CD5\u6253\u5F00\u53D6\u8272\u5668\uFF0C\u8BF7\u91CD\u8BD5\u3002"}):null,i.pending?(0,gn.jsx)("p",{className:"planning-load-status",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u5206\u7C7B"}):i.error!==null?(0,gn.jsxs)("p",{className:"planning-load-status",role:"status",children:["\u672A\u80FD\u8BFB\u53D6\u5206\u7C7B\u3002",(0,gn.jsx)("button",{type:"button",className:"planning-text-button",onClick:i.refresh,children:"\u91CD\u8BD5"})]}):null,y!==null?(0,gn.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,gn.jsx)("p",{children:D.uncertain?"\u4FDD\u5B58\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\uFF0C\u4ECD\u7136\u79BB\u5F00\u5206\u7C7B\uFF1F":y==="navigate"?"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u5206\u7C7B\u4FEE\u6539\u5E76\u5207\u6362\uFF1F":y==="switch"?"\u653E\u5F03\u5F53\u524D\u5206\u7C7B\u7684\u4FEE\u6539\uFF1F":"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u5206\u7C7B\u4FEE\u6539\uFF1F"}),(0,gn.jsxs)("div",{className:"planning-actions",children:[(0,gn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{y==="navigate"&&l?.(),f(null)},children:"\u7EE7\u7EED\u7F16\u8F91"}),(0,gn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{y==="switch"?C(_,!0):y==="navigate"?a?.():e()},children:"\u653E\u5F03"})]})]}):null]})}function yr({runtime:n}){let e=mn(n,"finance:settings",()=>n.financeSettingsGet({})),[t,r]=(0,Bn.useState)(""),[a,l]=(0,Bn.useState)(null),[s,o]=(0,Bn.useState)(!1),i=Mn(n);(0,Bn.useEffect)(()=>{a===null&&e.data!==null&&!e.pending&&(r(e.data.settings.default_currency),l(e.data.settings.revision))},[e.data,e.pending,a]);let p=async d=>{if(d.preventDefault(),a===null||i.frozen||!/^[A-Z]{3}$/.test(t))return;let g={mutation_id:Cn(),expected_revision:a,default_currency:t};await i.execute({mutationId:g.mutation_id,operation:"settings_update",label:"\u4FEE\u6539\u9ED8\u8BA4\u5E01\u79CD",send:()=>n.financeSettingsUpdate(g),lookup:()=>n.financeOperationGet({mutation_id:g.mutation_id})},()=>{l(null),o(!0),e.refresh()})};return(0,gn.jsxs)("form",{className:"planning-finance-preferences",onSubmit:d=>{p(d)},children:[(0,gn.jsx)(Ge,{label:"\u9ED8\u8BA4\u5E01\u79CD",value:t,disabled:a===null||i.frozen,onChange:d=>{r(d),o(!1)}}),(0,gn.jsx)("button",{type:"submit",className:"planning-icon-button",title:"\u4FDD\u5B58\u9ED8\u8BA4\u5E01\u79CD","aria-label":"\u4FDD\u5B58\u9ED8\u8BA4\u5E01\u79CD",disabled:a===null||i.frozen||t===e.data?.settings.default_currency||!/^[A-Z]{3}$/.test(t),children:(0,gn.jsx)(ne,{size:17})}),s?(0,gn.jsx)("span",{role:"status",className:"planning-muted",children:"\u5DF2\u4FDD\u5B58"}):null,(0,gn.jsx)(An,{state:i}),e.error!==null?(0,gn.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(e.error)," ",(0,gn.jsx)("button",{type:"button",className:"planning-text-button",onClick:e.refresh,children:"\u91CD\u8BD5"})]}):null]})}var Wn=E(_n());var T=E(J());function hr({runtime:n,today:e,timeZone:t,onEdit:r}){let a=we(n),[l,s]=(0,Wn.useState)(()=>yt(e)),[o,i]=(0,Wn.useState)("CNY"),p=(0,Wn.useRef)(!1),d=mn(n,"finance:budget-currency",()=>n.financeSettingsGet({}));(0,Wn.useEffect)(()=>{!p.current&&d.data!==null&&!d.pending&&(p.current=!0,i(d.data.settings.default_currency))},[d.data,d.pending]);let[g,b]=(0,Wn.useState)([null]),[m,N]=(0,Wn.useState)(!1),[v,c]=(0,Wn.useState)(""),[y,f]=(0,Wn.useState)(""),[_,j]=(0,Wn.useState)("active"),[u,R]=(0,Wn.useState)({category:"",search:"",archive:"active"}),[S,M]=(0,Wn.useState)(!1),[D,A]=(0,Wn.useState)(""),[V,C]=(0,Wn.useState)(!1),z=(0,Wn.useRef)(null),h=Mn(n),I=ht(l,e,t),G={filter:{range:I??{start_date:"",end_date:"",time_zone:t},archive:_,effective_currency:o,category:v||null,search:y||null,direction:null,min_amount:null,max_amount:null},records_page:{cursor:null,limit:1},budgets_page:{cursor:g.at(-1)??null,limit:50}},O=mn(n,`finance:budget-allocation:${JSON.stringify(G)}`,()=>a.mobileFinanceProjection(G),I!==null),Y=mn(n,`finance:budget-defaults:${o}`,()=>a.budgetDefaultsGet({currency:o})),$=!O.pending&&O.error===null?O.data:null,un=$?.budget_overview?.totals.find(w=>w.currency===o),k=un!==void 0&&/[1-9]/.test(un.monthly_amount),dn=$?.budget_overview?.categories.filter(w=>w.currency===o)??[],an=/^\d+(?:\.\d{1,4})?$/.test(D)&&D.length<=40,en=Number(l.year),P=Math.max(1e3,Math.min(9899,Math.floor(en/100)*100)),Z=Array.from({length:Math.min(100,9999-P)},(w,Nn)=>String(P+Nn)),yn=w=>{s(Nn=>({...Nn,...w})),b([null])},kn=w=>`${o} ${w}`,Fn=()=>{Y.pending||Y.error!==null||Y.data===null||h.frozen||(A(Y.data.defaults.monthly_amount),z.current=Y.data.defaults.revision,C(!1),M(!0),h.clearError())},$n=async w=>{if(w.preventDefault(),C(!0),!an||z.current===null||h.frozen)return;let Nn={mutation_id:Cn(),currency:o,monthly_amount:D,expected_revision:z.current};await h.execute({mutationId:Nn.mutation_id,operation:"budget_defaults_save",label:"\u8BBE\u7F6E\u6BCF\u6708\u603B\u9884\u7B97",send:()=>a.budgetDefaultsSave(Nn),lookup:()=>a.budgetDefaultsOperationGet({mutation_id:Nn.mutation_id})},()=>{M(!1),z.current=null,Y.refresh(),O.refresh()})};return(0,T.jsxs)("div",{className:"planning-budget-page",children:[(0,T.jsxs)("section",{className:"planning-budget-summary","aria-label":"\u9884\u7B97\u5206\u914D\u6C47\u603B","aria-busy":O.pending,children:[(0,T.jsxs)("div",{className:"planning-budget-period",children:[(0,T.jsxs)("select",{"aria-label":"\u9884\u7B97\u65F6\u95F4\u8303\u56F4",value:l.mode,onChange:w=>yn({mode:w.currentTarget.value}),disabled:h.frozen||S,children:[(0,T.jsx)("option",{value:"month",children:"\u6309\u6708"}),(0,T.jsx)("option",{value:"year",children:"\u6309\u5E74"}),(0,T.jsx)("option",{value:"custom",children:"\u81EA\u9009\u65E5\u671F"})]}),l.mode==="month"?(0,T.jsx)("input",{"aria-label":"\u9884\u7B97\u6708\u4EFD",type:"month",value:l.startMonth,onChange:w=>yn({startMonth:w.currentTarget.value})}):null,l.mode==="year"?(0,T.jsxs)("div",{className:"planning-budget-year",children:[(0,T.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u524D\u4E00\u767E\u5E74",disabled:P<=1e3,onClick:()=>yn({year:String(Math.max(1e3,en-100))}),children:(0,T.jsx)(ke,{size:16})}),(0,T.jsx)("select",{"aria-label":"\u9884\u7B97\u5E74\u4EFD",value:l.year,onChange:w=>yn({year:w.currentTarget.value}),children:Z.map(w=>(0,T.jsxs)("option",{value:w,children:[w,"\u5E74"]},w))}),(0,T.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u540E\u4E00\u767E\u5E74",disabled:P>=9899,onClick:()=>yn({year:String(Math.min(9998,en+100))}),children:(0,T.jsx)(ae,{size:16})})]}):null,l.mode==="custom"?(0,T.jsxs)("div",{className:"planning-budget-date-range",children:[(0,T.jsx)("input",{"aria-label":"\u9884\u7B97\u5F00\u59CB\u65E5\u671F",type:"date",value:l.startDate,max:l.endDate,onChange:w=>yn({startDate:w.currentTarget.value})}),(0,T.jsx)("span",{children:"\u81F3"}),(0,T.jsx)("input",{"aria-label":"\u9884\u7B97\u7ED3\u675F\u65E5\u671F",type:"date",value:l.endDate,min:l.startDate,onChange:w=>yn({endDate:w.currentTarget.value})})]}):null,(0,T.jsx)("select",{"aria-label":"\u9884\u7B97\u5E01\u79CD",value:o,disabled:S||h.frozen,onChange:w=>{p.current=!0,i(w.currentTarget.value),b([null])},children:[...new Set([...kt,o,...$?.budget_overview?.totals.map(w=>w.currency)??[]])].map(w=>(0,T.jsx)("option",{value:w,children:w},w))})]}),(0,T.jsxs)("div",{className:"planning-budget-summary-heading",children:[(0,T.jsx)("h3",{children:"\u9884\u7B97\u5206\u914D"}),(0,T.jsxs)("button",{type:"button",className:"planning-text-button",disabled:Y.pending||Y.error!==null||h.frozen||S,onClick:Fn,children:[(0,T.jsx)(zt,{size:14}),"\u6BCF\u6708\u603B\u9884\u7B97"]})]}),S?(0,T.jsxs)("form",{className:"planning-budget-default-editor",onSubmit:w=>{$n(w)},children:[(0,T.jsxs)("label",{children:["\u6BCF\u6708\u9ED8\u8BA4\u9884\u7B97 \xB7 ",o,(0,T.jsx)("input",{"aria-label":"\u6BCF\u6708\u9ED8\u8BA4\u9884\u7B97",inputMode:"decimal",value:D,disabled:h.frozen,onChange:w=>A(w.currentTarget.value)})]}),(0,T.jsx)("button",{type:"submit",className:"planning-icon-button",title:"\u4FDD\u5B58\u6BCF\u6708\u9884\u7B97","aria-label":"\u4FDD\u5B58\u6BCF\u6708\u9884\u7B97",disabled:h.frozen,children:(0,T.jsx)(Xe,{size:18})}),(0,T.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u53D6\u6D88\u4FEE\u6539","aria-label":"\u53D6\u6D88\u4FEE\u6539\u6BCF\u6708\u9884\u7B97",disabled:h.frozen,onClick:()=>{M(!1),h.clearError()},children:(0,T.jsx)(Un,{size:18})}),V&&!an?(0,T.jsx)("p",{className:"planning-error",role:"alert",children:"\u8BF7\u8F93\u5165\u975E\u8D1F\u91D1\u989D\uFF0C\u6700\u591A\u56DB\u4F4D\u5C0F\u6570\u3002"}):null]}):null,(0,T.jsx)(An,{state:h}),Y.error!==null?(0,T.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(Y.error)," ",(0,T.jsx)("button",{type:"button",className:"planning-text-button",onClick:Y.refresh,children:"\u91CD\u8BD5\u9884\u7B97\u8BBE\u7F6E"})]}):null,I===null?(0,T.jsx)("p",{className:"planning-error",role:"alert",children:"\u8BF7\u68C0\u67E5\u9884\u7B97\u8D77\u6B62\u65E5\u671F\u3002"}):null,O.pending?(0,T.jsx)("p",{className:"planning-loading",role:"status",children:"\u6B63\u5728\u8BA1\u7B97\u9884\u7B97"}):null,O.error!==null?(0,T.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(O.error)," ",(0,T.jsx)("button",{type:"button",className:"planning-text-button",onClick:O.refresh,children:"\u91CD\u8BD5"})]}):null,un!==void 0?(0,T.jsxs)(T.Fragment,{children:[(0,T.jsxs)("dl",{className:"planning-budget-metrics",children:[(0,T.jsxs)("div",{className:"is-total",children:[(0,T.jsx)("dt",{children:"\u9884\u7B97"}),(0,T.jsx)("dd",{children:k?kn(un.period_budget):(0,T.jsx)("span",{className:"planning-budget-unset",children:"\u672A\u8BBE\u7F6E\u603B\u9884\u7B97"})})]}),(0,T.jsxs)("div",{className:"is-allocated",children:[(0,T.jsxs)("dt",{children:["\u5DF2\u5206\u914D",un.allocated_percent!==null?(0,T.jsxs)("small",{children:[un.allocated_percent,"%"]}):null]}),(0,T.jsx)("dd",{children:kn(un.allocated)})]}),(0,T.jsxs)("div",{className:`is-remaining${un.remaining.startsWith("-")&&k?" is-over":""}`,children:[(0,T.jsxs)("dt",{children:["\u7ED3\u4F59",un.remaining_percent!==null?(0,T.jsxs)("small",{children:[un.remaining_percent,"%"]}):null]}),(0,T.jsx)("dd",{children:k?kn(un.remaining):"\u2014"})]}),(0,T.jsxs)("div",{className:"is-actual",children:[(0,T.jsx)("dt",{children:"\u5B9E\u9645\u652F\u51FA"}),(0,T.jsx)("dd",{children:kn(un.actual_expense)})]})]}),un.remaining_percent!==null?(0,T.jsx)("div",{className:"planning-budget-meter",role:"meter","aria-label":"\u9884\u7B97\u5DF2\u5206\u914D\u6BD4\u4F8B","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":Math.min(100,Math.max(0,Number(un.allocated_percent))),"aria-valuetext":`${un.allocated_percent}%`,children:(0,T.jsx)("span",{style:{width:`${Math.min(100,Math.max(0,Number(un.allocated_percent)))}%`}})}):null,I!==null?(0,T.jsxs)("p",{className:"planning-budget-period-note",children:[I.start_date," \u81F3 ",ln(I.end_date,-1)," \xB7 \u6708\u5747 ",kn(un.monthly_amount),v||y||_!=="active"?" \xB7 \u5DF2\u7B5B\u9009":""]}):null]}):$!==null?(0,T.jsx)("p",{className:"planning-error",role:"status",children:"\u9884\u7B97\u6C47\u603B\u6682\u4E0D\u53EF\u7528"}):null]}),dn.length>0&&$!==null?(0,T.jsxs)("section",{className:"planning-budget-categories","aria-label":"\u5206\u7C7B\u9884\u7B97\u5206\u914D",children:[(0,T.jsx)("h3",{children:"\u5206\u7C7B\u5206\u914D"}),(0,T.jsx)("ul",{children:dn.map(w=>(0,T.jsxs)("li",{children:[(0,T.jsx)(Tt,{title:w.category,categories:$.category_metadata}),(0,T.jsx)("strong",{children:kn(w.allocated)}),w.percent!==null?(0,T.jsxs)("span",{children:[w.percent,"%"]}):null]},w.category??"uncategorized"))})]}):null,(0,T.jsxs)("section",{className:"planning-budget-details","aria-label":"\u9884\u7B97\u660E\u7EC6",children:[(0,T.jsxs)("div",{className:"planning-section-header",children:[(0,T.jsxs)("h3",{children:["\u9884\u7B97\u660E\u7EC6",$!==null?(0,T.jsxs)("small",{children:[" ",$.budget_count,"\u9879"]}):null]}),(0,T.jsxs)("button",{type:"button",className:"planning-filter-trigger","aria-label":"\u7B5B\u9009\u9884\u7B97","aria-expanded":m,onClick:()=>{m||R({category:v,search:y,archive:_}),N(w=>!w)},children:[(0,T.jsx)(et,{size:17}),"\u7B5B\u9009",v||y||_!=="active"?" \xB7 \u5DF2\u5E94\u7528":""]})]}),m?(0,T.jsxs)("form",{className:"planning-budget-filters",onSubmit:w=>{w.preventDefault(),c(u.category),f(u.search.trim()),j(u.archive),b([null]),N(!1)},children:[(0,T.jsx)(xe,{runtime:n,value:u.category,label:"\u9884\u7B97\u5206\u7C7B",onChange:w=>R(Nn=>({...Nn,category:w}))}),(0,T.jsxs)("label",{children:["\u641C\u7D22",(0,T.jsx)("input",{"aria-label":"\u641C\u7D22\u9884\u7B97",type:"search",maxLength:256,value:u.search,onChange:w=>R(Nn=>({...Nn,search:w.currentTarget.value}))})]}),(0,T.jsxs)("label",{children:["\u8BB0\u5F55\u8303\u56F4",(0,T.jsxs)("select",{"aria-label":"\u9884\u7B97\u5F52\u6863\u8303\u56F4",value:u.archive,onChange:w=>R(Nn=>({...Nn,archive:w.currentTarget.value})),children:[(0,T.jsx)("option",{value:"active",children:"\u5F53\u524D\u9884\u7B97"}),(0,T.jsx)("option",{value:"archived",children:"\u5DF2\u5F52\u6863"}),(0,T.jsx)("option",{value:"all",children:"\u5168\u90E8"})]})]}),(0,T.jsx)("button",{type:"submit",className:"planning-button planning-button--primary",children:"\u7B5B\u9009"})]}):null,(0,T.jsx)("ul",{className:"planning-record-list planning-budget-record-list",children:$?.budgets.budgets.map(w=>(0,T.jsx)("li",{children:(0,T.jsxs)("button",{type:"button",className:"planning-record planning-budget-record",style:{backgroundColor:`${Re(w.budget.category,$.category_metadata)}14`},onClick:()=>r({kind:"budget",entityId:w.budget.budget_id}),children:[(0,T.jsxs)("span",{className:"planning-record-main",children:[(0,T.jsx)("strong",{children:w.budget.title}),(0,T.jsxs)("span",{className:"planning-record-meta",children:[(0,T.jsxs)("time",{children:[w.budget.period_start_date," \u81F3 ",ln(w.budget.period_end_date,-1)]}),w.budget.category!==w.budget.title?(0,T.jsx)(Tt,{title:w.budget.category,categories:$.category_metadata}):null]})]}),(0,T.jsxs)("span",{className:"planning-money",children:[(0,T.jsx)("strong",{children:kn(w.allocated_in_range)}),w.allocation_percent!==null?(0,T.jsxs)("small",{children:["\u5360\u603B\u9884\u7B97 ",w.allocation_percent,"%"]}):null]})]})},w.budget.budget_id))}),$?.budget_count===0?(0,T.jsx)("p",{className:"planning-empty",children:"\u5F53\u524D\u65E5\u671F\u8303\u56F4\u6682\u65E0\u5206\u7C7B\u9884\u7B97"}):null,$!==null&&(g.length>1||$.budgets.next_cursor!==null)?(0,T.jsxs)("nav",{className:"planning-finance-pagination","aria-label":"\u9884\u7B97\u660E\u7EC6\u5206\u9875",children:[(0,T.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u4E0A\u4E00\u9875\u9884\u7B97",disabled:g.length<=1,onClick:()=>b(w=>w.slice(0,-1)),children:(0,T.jsx)(ke,{size:16})}),(0,T.jsxs)("span",{children:["\u7B2C ",g.length," \u9875"]}),(0,T.jsx)("button",{type:"button",className:"planning-icon-button","aria-label":"\u4E0B\u4E00\u9875\u9884\u7B97",disabled:$.budgets.next_cursor===null,onClick:()=>{$.budgets.next_cursor!==null&&b(w=>[...w,$.budgets.next_cursor])},children:(0,T.jsx)(ae,{size:16})})]}):null]})]})}var q=E(J());function xr({runtime:n,today:e,timeZone:t,initialDateRange:r,initialSection:a="records",onEdit:l,onSectionChange:s,onSendAnalysis:o,onCategories:i}){let[p,d]=(0,fe.useState)(()=>yt(e,r)),[g,b]=(0,fe.useState)(St),[m,N]=(0,fe.useState)(p),[v,c]=(0,fe.useState)(g),[y,f]=(0,fe.useState)(!1),[_,j]=(0,fe.useState)(""),[u,R]=(0,fe.useState)(a==="budgets"?"budgets":"records"),[S,M]=(0,fe.useState)([null]);(0,fe.useEffect)(()=>R(a==="budgets"?"budgets":"records"),[a]);let D=ht(p,e,t),A={range:D??{start_date:"",end_date:"",time_zone:t},archive:g.archive,direction:g.direction||null,effective_currency:g.currency||null,category:g.category.trim()||null,search:g.search.trim()||null,min_amount:g.minAmount||null,max_amount:g.maxAmount||null},V={filter:A,records_page:{cursor:S.at(-1)??null,limit:50},budgets_page:{cursor:null,limit:1}},C=mn(n,`finance:projection:${JSON.stringify(V)}`,()=>we(n).mobileFinanceProjection(V),D!==null&&u!=="budgets"),z=!C.pending&&C.error===null?C.data:null,h=$=>{if($.preventDefault(),ht(m,e,t)===null||!yi(v.minAmount,v.maxAmount)||v.currency!==""&&!/^[A-Z]{3}$/.test(v.currency)){j("\u8BF7\u68C0\u67E5\u65E5\u671F\u3001\u5E01\u79CD\u548C\u91D1\u989D\u8303\u56F4\u3002");return}d(m),b(v),M([null]),f(!1),j("")},I=$=>{R($),s?.($)},B=S,G=z?.records.next_cursor,O=z?.record_count,Y=g!==St&&Object.entries(g).some(([$,un])=>un!==St[$])||p.mode!=="month"||p.startMonth!==e.slice(0,7);return u==="budgets"?(0,q.jsxs)("section",{className:"planning-finance-panel","aria-label":"\u6536\u652F\u4E0E\u9884\u7B97",children:[(0,q.jsxs)("header",{className:"planning-finance-topline",children:[(0,q.jsxs)("fieldset",{className:"planning-view-segment","aria-label":"\u8D22\u52A1\u89C6\u56FE",children:[(0,q.jsx)("button",{type:"button","aria-pressed":!1,onClick:()=>I("records"),children:"\u660E\u7EC6"}),(0,q.jsx)("button",{type:"button","aria-pressed":!0,children:"\u9884\u7B97"})]}),(0,q.jsxs)("button",{type:"button",className:"planning-category-add",title:"\u6DFB\u52A0\u5206\u7C7B","aria-label":"\u6DFB\u52A0\u5206\u7C7B",onClick:i,children:[(0,q.jsx)(ba,{size:16}),(0,q.jsx)("span",{children:"\u5206\u7C7B"}),(0,q.jsx)(Sn,{size:14})]})]}),(0,q.jsx)(hr,{runtime:n,today:e,timeZone:t,onEdit:l})]}):(0,q.jsxs)("section",{className:"planning-finance-panel","aria-label":"\u6536\u652F\u4E0E\u9884\u7B97",children:[(0,q.jsxs)("header",{className:"planning-finance-topline",children:[(0,q.jsx)("fieldset",{className:"planning-view-segment","aria-label":"\u8D22\u52A1\u89C6\u56FE",children:[["records","\u660E\u7EC6"],["budgets","\u9884\u7B97"]].map(([$,un])=>(0,q.jsx)("button",{type:"button","aria-pressed":u===$,onClick:()=>I($),children:un},$))}),(0,q.jsxs)("div",{className:"planning-finance-quick-actions",children:[(0,q.jsxs)("button",{type:"button",className:`planning-filter-trigger${Y?" is-filtered":""}`,title:"\u641C\u7D22\u4E0E\u65E5\u671F\u7B5B\u9009","aria-label":"\u7B5B\u9009\u6536\u652F","aria-expanded":y,onClick:()=>{y||(N(p),c(g),j("")),f($=>!$)},children:[(0,q.jsx)(et,{size:18}),(0,q.jsxs)("span",{children:["\u7B5B\u9009",Y?" \xB7 \u5DF2\u5E94\u7528":""]})]}),(0,q.jsxs)("button",{type:"button",className:"planning-category-add",title:"\u6DFB\u52A0\u5206\u7C7B","aria-label":"\u6DFB\u52A0\u5206\u7C7B",onClick:i,children:[(0,q.jsx)(ba,{size:16}),(0,q.jsx)("span",{children:"\u5206\u7C7B"}),(0,q.jsx)(Sn,{size:14})]})]})]}),y?(0,q.jsxs)("div",{className:"planning-finance-filter-panel",children:[(0,q.jsxs)("form",{onSubmit:h,children:[(0,q.jsx)(fr,{runtime:n,range:m,filter:v,onRange:N,onFilter:c}),_?(0,q.jsx)("p",{className:"planning-error",role:"alert",children:_}):null,(0,q.jsxs)("div",{className:"planning-actions planning-filter-submit",children:[(0,q.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>{N(yt(e)),c(St),j("")},children:"\u6E05\u9664\u6761\u4EF6"}),(0,q.jsx)("button",{type:"button",className:"planning-button",onClick:()=>f(!1),children:"\u53D6\u6D88"}),(0,q.jsx)("button",{type:"submit",className:"planning-button planning-button--primary",children:"\u7B5B\u9009"})]})]}),(0,q.jsxs)("details",{className:"planning-finance-more-options",children:[(0,q.jsx)("summary",{children:"\u6536\u652F\u9009\u9879"}),(0,q.jsx)(yr,{runtime:n})]})]}):null,D!==null?(0,q.jsxs)("p",{className:"planning-finance-range-label",children:[D.start_date," \u81F3 ",ln(D.end_date,-1),[g.search?`\u641C\u7D22\uFF1A${g.search}`:null,g.category,g.currency,g.direction==="income"?"\u6536\u5165":g.direction==="expense"?"\u652F\u51FA":null,g.archive==="all"?null:g.archive==="archived"?"\u5DF2\u5F52\u6863":"\u672A\u5F52\u6863"].filter(Boolean).map($=>` \xB7 ${$}`).join("")]}):null,C.error!==null?(0,q.jsxs)("div",{className:"planning-error",role:"alert",children:[tn(C.error)," ",(0,q.jsx)("button",{type:"button",className:"planning-text-button",onClick:C.refresh,children:"\u91CD\u8BD5\u8BFB\u53D6"})]}):null,C.pending?(0,q.jsx)("p",{className:"planning-loading",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u6536\u652F"}):null,z!==null?(0,q.jsxs)("section",{className:"planning-finance-totals","aria-label":"\u7B5B\u9009\u8D22\u52A1\u6C47\u603B",children:[z.totals.map($=>(0,q.jsxs)("div",{className:"planning-currency-summary",children:[(0,q.jsx)("strong",{children:$.currency}),(0,q.jsxs)("span",{children:["\u6536\u5165 ",(0,q.jsx)("b",{children:$.income})]}),(0,q.jsxs)("span",{children:["\u652F\u51FA ",(0,q.jsx)("b",{children:$.expense})]}),(0,q.jsxs)("span",{children:["\u7ED3\u4F59 ",(0,q.jsx)("b",{children:$.net})]})]},$.currency)),z.totals.length===0?(0,q.jsx)("p",{className:"planning-muted",children:"\u5F53\u524D\u8303\u56F4\u6682\u65E0\u6536\u652F"}):null]}):null,(0,q.jsxs)("div",{className:"planning-finance-content is-records",children:[(0,q.jsx)(ur,{runtime:n,today:e,timeZone:t,filter:A,onSendAnalysis:o}),z!==null?(0,q.jsxs)("section",{className:"planning-finance-rows","aria-label":"\u6536\u652F\u5217\u8868",children:[(0,q.jsxs)("div",{className:"planning-section-header",children:[(0,q.jsx)("h3",{children:"\u6536\u652F\u660E\u7EC6"}),(0,q.jsxs)("span",{className:"planning-muted",children:["\u5171 ",O," \u6761"]})]}),(0,q.jsx)("ul",{className:"planning-record-list",children:z.records.records.map($=>(0,q.jsx)("li",{children:(0,q.jsxs)("button",{type:"button",className:"planning-record",style:{backgroundColor:`${Re($.category,z.category_metadata)}1A`},onClick:()=>l({kind:"record",entityId:$.record_id}),children:[(0,q.jsxs)("span",{className:"planning-record-main",children:[(0,q.jsx)("strong",{children:$.title||($.direction==="expense"?"\u652F\u51FA":"\u6536\u5165")}),(0,q.jsxs)("span",{className:"planning-record-meta",children:[(0,q.jsx)("time",{children:$.date}),(0,q.jsx)(Tt,{title:$.category,categories:z.category_metadata})]})]}),(0,q.jsxs)("span",{className:`planning-money${$.direction==="income"?" is-income":""}`,children:[(0,q.jsxs)("strong",{children:[$.direction==="expense"?"-":"+",Ta($.manual_conversion??$.money)]}),$.manual_conversion!==null?(0,q.jsxs)("small",{children:["\u539F\u5E01 ",Ta($.money)]}):null]})]})},$.record_id))}),z.records.records.length===0?(0,q.jsx)("p",{className:"planning-empty",children:"\u5F53\u524D\u8303\u56F4\u6682\u65E0\u8BB0\u5F55"}):null,(0,q.jsxs)("nav",{className:"planning-finance-pagination","aria-label":"\u8D22\u52A1\u5217\u8868\u5206\u9875",children:[(0,q.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u4E0A\u4E00\u9875","aria-label":"\u4E0A\u4E00\u9875",disabled:B.length<=1,onClick:()=>M(B.slice(0,-1)),children:(0,q.jsx)(ke,{size:16})}),(0,q.jsxs)("span",{children:["\u7B2C ",B.length," \u9875"]}),(0,q.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u4E0B\u4E00\u9875","aria-label":"\u4E0B\u4E00\u9875",disabled:G==null,onClick:()=>{G!=null&&M([...B,G])},children:(0,q.jsx)(ae,{size:16})})]})]}):null]})]})}var be=E(_n());var ce=E(_n());function Je(n,e,t,r=!0){let[a,l]=(0,ce.useState)(null),s=(0,ce.useRef)(t);s.current=t;let o=(0,ce.useRef)(0),i=(0,ce.useRef)(!1),p=(0,ce.useRef)(a);p.current=a;let d=(0,ce.useCallback)(m=>{p.current=m,l(m)},[]),g=(0,ce.useCallback)(m=>{let N=++o.current,v=p.current;d({runtime:n,key:e,data:v?.runtime===n&&v.key===e?v.data:null,error:null,pending:!0}),s.current(m).then(c=>{if(!i.current||N!==o.current)return;let y=p.current,f=m!==null&&y?.runtime===n&&y.key===e?y.data:null;if(f!==null&&f.change_cursor!==c.change_cursor){g(null);return}let _=new Map(f?.items.map(u=>[u.item_id,u])??[]);for(let u of c.items)_.set(u.item_id,u);let j=new Map(f?.task_progress.map(u=>[u.task_id,u])??[]);for(let u of c.task_progress)j.set(u.task_id,u);d({runtime:n,key:e,data:{...c,items:Array.from(_.values()),task_progress:Array.from(j.values())},error:null,pending:!1})},c=>{if(i.current&&N===o.current){let y=p.current;d({runtime:n,key:e,data:y?.runtime===n&&y.key===e?y.data:null,error:c,pending:!1})}})},[e,n,d]);(0,ce.useEffect)(()=>{if(!r)return;i.current=!0;let m=!0,N=!1,v=n.subscribeChanged(()=>{o.current+=1,!N&&(N=!0,queueMicrotask(()=>{N=!1,m&&g(null)}))});return g(null),()=>{m=!1,i.current=!1,o.current+=1,v()}},[r,g,n]);let b=a?.runtime===n&&a.key===e?a:null;return{data:r?b?.data??null:null,error:r?b?.error??null:null,pending:r&&(b?.pending??!0),refresh:()=>g(null),loadMore:()=>{let m=p.current;m?.runtime===n&&m.key===e&&!m.pending&&m.data?.next_cursor!=null&&g(m.data.next_cursor)}}}var on=E(J());function vr({runtime:n,item:e,progress:t,filters:r,selectedId:a,onSelect:l,onCreateChild:s,compact:o,depth:i=0}){let[p,d]=(0,be.useState)(!1),[g,b]=(0,be.useState)(!1),[m,N]=(0,be.useState)(null),v=(0,be.useRef)(!0),c=(0,be.useRef)(!1),y=(0,be.useRef)(null),f={...r,task_statuses:[],roots_only:!1,parent_task_id:e.item_id,undated_only:!1},_=Je(n,`tasks:children:${JSON.stringify(f)}`,S=>n.itemsList({page:{cursor:S,limit:50},filters:f}),p&&e.task_has_children),j=new Map(_.data?.task_progress.map(S=>[S.task_id,S])??[]),u=t===void 0||t.total_leaf_tasks===0?0:Math.round(100*t.completed_leaf_tasks/t.total_leaf_tasks);(0,be.useEffect)(()=>(v.current=!0,()=>{v.current=!1}),[]),(0,be.useEffect)(()=>Lt(n,S=>{!v.current||y.current!==S.mutationId||(y.current=null,S.status==="committed"?N(null):N(S.error))}),[n]);let R=async S=>{if(c.current||e.task_has_children||e.effectively_archived||m instanceof Ln)return;c.current=!0,b(!0),N(null);let M=Cn();y.current=M;try{await _e(n,M,"task_complete",()=>n.taskComplete({mutation_id:M,precondition:he(e),completed:S}))}catch(D){v.current&&N(D)}finally{c.current=!1,v.current&&b(!1)}};return(0,on.jsxs)("li",{className:"planning-task-node",children:[(0,on.jsxs)("div",{className:`planning-task-row${e.task_status==="completed"?" is-complete":""}${a===e.item_id?" is-selected":""}`,children:[e.task_has_children?(0,on.jsx)("button",{type:"button",className:"planning-icon-button planning-task-expand",title:p?"\u6536\u8D77":"\u5C55\u5F00","aria-label":`${e.title} ${p?"\u6536\u8D77":"\u5C55\u5F00"}\u5B50\u4EFB\u52A1`,"aria-expanded":p,onClick:()=>d(S=>!S),children:p?(0,on.jsx)(nt,{size:15}):(0,on.jsx)(ae,{size:15})}):(0,on.jsx)("span",{className:"planning-task-expand-space"}),e.task_has_children?e.task_status==="completed"?(0,on.jsx)(ni,{className:"planning-task-parent-icon",size:18,"aria-label":`${e.title} \u5DF2\u5B8C\u6210`}):(0,on.jsx)(Ie,{className:"planning-task-parent-icon",size:16,"aria-label":"\u7236\u4EFB\u52A1"}):(0,on.jsx)("input",{type:"checkbox",className:"planning-task-checkbox","aria-label":`${e.title} \u5B8C\u6210`,checked:e.task_status==="completed",disabled:g||e.effectively_archived||m instanceof Ln,onChange:S=>{R(S.currentTarget.checked)}}),(0,on.jsxs)("button",{type:"button",className:"planning-task-content","aria-current":a===e.item_id?"true":void 0,onClick:()=>l(e.item_id),children:[(0,on.jsx)("strong",{children:e.title}),(0,on.jsxs)("span",{children:[e.task_date??"\u65E0\u65E5\u671F",e.task_has_children?` \xB7 ${_t[e.task_status??"todo"]}`:e.task_status==="completed"?" \xB7 \u5DF2\u5B8C\u6210":""]})]}),e.task_has_children&&t!==void 0?(0,on.jsxs)("span",{className:"planning-task-progress",children:[(0,on.jsxs)("b",{children:[u,"%"]}),(0,on.jsx)("span",{role:"progressbar","aria-label":`${e.title} \u8FDB\u5EA6`,"aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":u,children:(0,on.jsx)("i",{style:{width:`${u}%`}})})]}):null,!o&&!e.effectively_archived&&s!==void 0?(0,on.jsx)("button",{type:"button",className:"planning-icon-button planning-task-add",title:"\u65B0\u5EFA\u5B50\u4EFB\u52A1","aria-label":`${e.title} \u65B0\u5EFA\u5B50\u4EFB\u52A1`,onClick:()=>s(e.item_id),children:(0,on.jsx)(Sn,{size:15})}):null]}),m!==null?(0,on.jsx)("p",{className:"planning-error",role:"alert",children:tn(m)}):null,p&&e.task_has_children?(0,on.jsxs)("div",{className:"planning-task-children",style:i>=3?{marginLeft:0,paddingLeft:0}:void 0,children:[_.error!==null?(0,on.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(_.error)," ",(0,on.jsx)("button",{type:"button",className:"planning-text-button",onClick:_.refresh,children:"\u91CD\u8BD5"})]}):null,_.data===null&&_.pending?(0,on.jsx)("p",{className:"planning-muted",children:"\u6B63\u5728\u8BFB\u53D6"}):null,(0,on.jsx)("ul",{className:"planning-task-tree","aria-label":`${e.title} \u5B50\u4EFB\u52A1`,children:_.data?.items.map(S=>(0,on.jsx)(vr,{runtime:n,item:S,progress:j.get(S.item_id),filters:r,...a===void 0?{}:{selectedId:a},onSelect:l,...s===void 0?{}:{onCreateChild:s},compact:o,depth:i+1},S.item_id))}),_.data?.next_cursor!=null?(0,on.jsx)("button",{type:"button",className:"planning-text-button",disabled:_.pending,onClick:_.loadMore,children:"\u66F4\u591A\u5B50\u4EFB\u52A1"}):null]}):null]})}function Pr({runtime:n,title:e,filters:t,onSelect:r,onCreate:a,onCreateChild:l,selectedId:s,compact:o=!1,headerControls:i}){let p=Je(n,JSON.stringify(t),g=>n.itemsList({page:{cursor:g,limit:o?20:50},filters:t})),d=new Map(p.data?.task_progress.map(g=>[g.task_id,g])??[]);return(0,on.jsxs)("section",{className:`planning-list-panel${o?" planning-list-panel--compact":""}`,"aria-label":e,children:[(0,on.jsxs)("header",{className:"planning-section-header",children:[(0,on.jsx)("h2",{children:e}),(0,on.jsxs)("div",{className:"planning-actions",children:[i,(0,on.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5237\u65B0","aria-label":`\u5237\u65B0${e}`,disabled:p.pending,onClick:p.refresh,children:(0,on.jsx)(Tn,{size:16})}),a!==void 0?(0,on.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u65B0\u5EFA","aria-label":`\u65B0\u5EFA${e}`,onClick:a,children:(0,on.jsx)(Sn,{size:16})}):null]})]}),p.error!==null?(0,on.jsx)("p",{className:"planning-error",role:"alert",children:tn(p.error)}):null,(0,on.jsx)("ul",{className:"planning-task-tree planning-record-list","aria-busy":p.pending,children:p.data?.items.map(g=>g.kind==="task"?(0,on.jsx)(vr,{runtime:n,item:g,progress:d.get(g.item_id),filters:t,...s===void 0?{}:{selectedId:s},onSelect:r,...l===void 0?{}:{onCreateChild:l},compact:o},g.item_id):(0,on.jsx)("li",{children:(0,on.jsxs)("button",{type:"button",className:"planning-record planning-record--event",onClick:()=>r(g.item_id),children:[(0,on.jsx)("span",{className:"planning-record-icon",children:g.effectively_archived?(0,on.jsx)(De,{size:16}):(0,on.jsx)(Pe,{size:16})}),(0,on.jsxs)("span",{className:"planning-record-main",children:[(0,on.jsx)("strong",{children:g.title}),(0,on.jsx)("span",{children:rt(g.schedule)})]})]})},g.item_id))}),p.data!==null&&p.data.items.length===0?(0,on.jsx)("p",{className:"planning-empty",children:"\u6682\u65E0\u8BB0\u5F55"}):null,p.data===null&&p.pending?(0,on.jsx)("p",{className:"planning-muted",children:"\u6B63\u5728\u8BFB\u53D6"}):null,p.data?.next_cursor!=null?(0,on.jsx)("button",{type:"button",className:"planning-button planning-load-more",disabled:p.pending,onClick:p.loadMore,children:p.pending?"\u6B63\u5728\u8BFB\u53D6":"\u663E\u793A\u66F4\u591A"}):null]})}var Qn=E(_n());var sn=E(J());function kr({runtime:n,occurrence:e,date:t,timeZone:r,onClose:a,onSaved:l,onSelectSeries:s,navigationRequested:o=!1,onNavigationConfirmed:i,onNavigationCancelled:p}){let[d,g]=(0,Qn.useState)(()=>He(e.kind,t,r)),[b,m]=(0,Qn.useState)(null),[N,v]=(0,Qn.useState)(null),[c,y]=(0,Qn.useState)(!1),f=(0,Qn.useRef)(!1),_=(0,Qn.useRef)(!0),[j,u]=(0,Qn.useState)(null),[R,S]=(0,Qn.useState)(null),M=(0,Qn.useRef)(null),D=(0,Qn.useRef)(!1),A=Mn(n),V=mn(n,`occurrence:parent:${e.item_id}`,()=>n.get({item_id:e.item_id}));(0,Qn.useEffect)(()=>{_.current=!0;let O=M.current;return O?.showModal(),()=>{_.current=!1,O?.close()}},[]),(0,Qn.useEffect)(()=>{if(!D.current&&V.data!==null){D.current=!0;let O=ee({...V.data.item,schedule:e.schedule},t,r);g(O),m(O)}},[t,e.schedule,V.data,r]);let C=b!==null&&JSON.stringify(b)!==JSON.stringify(d);(0,Qn.useEffect)(()=>{!o||A.busy||c||(C||A.uncertain?S("navigate"):i?.())},[C,A.busy,c,A.uncertain,o,i]);let z=()=>{A.busy||f.current||(C||A.uncertain?S("discard"):a())};oe(z);let h=(O,Y)=>{g($=>({...$,[O]:Y,startChoiceMs:null,endChoiceMs:null})),v(null),u(null)},I=async O=>{if(!(f.current||A.frozen||V.data===null)){f.current=!0,y(!0),v(null);try{let Y=null;if(O==="reschedule"&&(Y=await st(n,d,{...V.data.item,schedule:e.schedule})),!_.current)return;let $={mutation_id:Cn(),series_id:e.series_id,occurrence_id:e.occurrence_id,expected_revision:e.revision,action:O,original_schedule:{...e.original_schedule},schedule:Y};await A.execute({mutationId:$.mutation_id,operation:"planning.occurrence.change",label:"\u4FEE\u6539\u672C\u6B21\u53D1\u751F",send:()=>n.occurrenceChange($),lookup:()=>n.scheduleOperationGet({mutation_id:$.mutation_id})},l)}catch(Y){if(!_.current)return;v(Y),Y instanceof We&&u(Y)}finally{f.current=!1,_.current&&y(!1)}}},B=O=>{O.preventDefault(),I("reschedule")},G=A.frozen||c||b===null;return(0,sn.jsxs)("dialog",{ref:M,className:"planning-editor","aria-label":"\u672C\u6B21\u53D1\u751F\u8BE6\u60C5",onCancel:O=>{O.preventDefault(),z()},children:[(0,sn.jsxs)("header",{className:"planning-editor-header",children:[(0,sn.jsxs)("div",{children:[(0,sn.jsx)("span",{className:"planning-kind-label",children:e.status==="archived"?"\u672C\u6B21\u5DF2\u7ED3\u675F":e.status==="skipped"?"\u672C\u6B21\u5DF2\u8DF3\u8FC7":"\u672C\u6B21\u65E5\u7A0B"}),(0,sn.jsx)("h2",{children:e.title})]}),(0,sn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5173\u95ED","aria-label":"\u5173\u95ED\u672C\u6B21\u8BE6\u60C5",disabled:A.busy||c,onClick:z,children:(0,sn.jsx)(Un,{size:18})})]}),(0,sn.jsxs)("form",{className:"planning-editor-form",onSubmit:B,children:[(0,sn.jsxs)("div",{className:"planning-editor-body",children:[(0,sn.jsxs)("fieldset",{className:"planning-fields",disabled:G||e.status==="archived",children:[(0,sn.jsxs)("label",{className:"planning-field",children:["\u5B89\u6392",(0,sn.jsxs)("select",{value:d.scheduleMode,onChange:O=>h("scheduleMode",O.currentTarget.value),children:[(0,sn.jsx)("option",{value:"all_day",children:"\u5168\u5929"}),(0,sn.jsx)("option",{value:"timed",children:"\u6307\u5B9A\u65F6\u95F4"})]})]}),(0,sn.jsxs)("div",{className:"planning-field-grid",children:[(0,sn.jsxs)("label",{className:"planning-field",children:["\u5F00\u59CB\u65E5\u671F",(0,sn.jsx)("input",{type:"date",required:!0,value:d.startDate,onChange:O=>h("startDate",O.currentTarget.value)})]}),(0,sn.jsxs)("label",{className:"planning-field",children:["\u7ED3\u675F\u65E5\u671F",(0,sn.jsx)("input",{type:"date",required:!0,min:d.startDate,value:d.endDate,onChange:O=>h("endDate",O.currentTarget.value)})]}),d.scheduleMode==="timed"?(0,sn.jsxs)(sn.Fragment,{children:[(0,sn.jsxs)("label",{className:"planning-field",children:["\u5F00\u59CB\u65F6\u95F4",(0,sn.jsx)("input",{type:"time",required:!0,value:d.startTime,onChange:O=>h("startTime",O.currentTarget.value)})]}),(0,sn.jsxs)("label",{className:"planning-field",children:["\u7ED3\u675F\u65F6\u95F4",(0,sn.jsx)("input",{type:"time",required:!0,value:d.endTime,onChange:O=>h("endTime",O.currentTarget.value)})]}),(0,sn.jsxs)("label",{className:"planning-field planning-field--wide",children:["\u65F6\u533A",(0,sn.jsx)("input",{required:!0,value:d.timeZone,onChange:O=>h("timeZone",O.currentTarget.value)})]})]}):null]})]}),(0,sn.jsx)("button",{type:"button",className:"planning-text-button",disabled:G||C,onClick:()=>s(e.item_id),children:"\u6574\u7EC4\u8BE6\u60C5"}),V.error!==null?(0,sn.jsxs)("p",{className:"planning-error",role:"alert",children:[tn(V.error)," ",(0,sn.jsxs)("button",{type:"button",className:"planning-text-button",onClick:V.refresh,children:[(0,sn.jsx)(Tn,{size:14}),"\u91CD\u8BD5"]})]}):null,N!==null?(0,sn.jsx)("p",{className:"planning-error",role:"alert",children:tn(N)}):null,j!==null?(0,sn.jsxs)("fieldset",{className:"planning-time-choice",children:[(0,sn.jsx)("legend",{children:j.field==="start"?"\u5F00\u59CB\u65F6\u523B":"\u7ED3\u675F\u65F6\u523B"}),j.candidates.map(O=>(0,sn.jsxs)("label",{children:[(0,sn.jsx)("input",{type:"radio",checked:(j.field==="start"?d.startChoiceMs:d.endChoiceMs)===O.unix_ms,onChange:()=>{g(Y=>({...Y,[j.field==="start"?"startChoiceMs":"endChoiceMs"]:O.unix_ms})),v(null)}}),Yt(O.offset_seconds)]},O.unix_ms))]}):null,(0,sn.jsx)(An,{state:A}),R!==null?(0,sn.jsxs)("div",{className:"planning-confirm",role:"alert",children:[(0,sn.jsx)("p",{children:R==="delete"?"\u5220\u9664\u672C\u6B21\u65E5\u7A0B\uFF1F\u540E\u7EED\u91CD\u590D\u4E0D\u53D7\u5F71\u54CD\u3002":A.uncertain?"\u64CD\u4F5C\u7ED3\u679C\u5C1A\u672A\u786E\u8BA4\uFF0C\u4ECD\u7136\u79BB\u5F00\uFF1F":"\u653E\u5F03\u672A\u4FDD\u5B58\u7684\u8F93\u5165\uFF1F"}),(0,sn.jsxs)("div",{className:"planning-actions",children:[(0,sn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{R==="navigate"&&p?.(),S(null)},children:"\u53D6\u6D88"}),(0,sn.jsx)("button",{type:"button",className:"planning-button",onClick:()=>{R==="delete"?I("delete"):R==="navigate"?i?.():a()},children:"\u786E\u8BA4"})]})]}):null]}),(0,sn.jsxs)("footer",{className:"planning-editor-actions",children:[e.status!=="archived"?(0,sn.jsxs)("button",{type:"submit",className:"planning-button planning-button--primary",disabled:G||!C,children:[(0,sn.jsx)(ne,{size:15}),"\u4FDD\u5B58\u672C\u6B21\u5B89\u6392"]}):null,e.status!=="deleted"?(0,sn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5220\u9664\u672C\u6B21\u65E5\u7A0B","aria-label":"\u5220\u9664\u672C\u6B21\u65E5\u7A0B",disabled:G||C,onClick:()=>S("delete"),children:(0,sn.jsx)(pe,{size:17})}):null]})]})]})}var dt=E(_n());var nn=E(J());function _r(n){return n===null?"\u672A\u5B89\u6392":`${n.kind==="all_day"?n.start_date:Kn(n.time_zone)(n.start_unix_ms).date} \xB7 ${rt(n)}`}function wr({runtime:n,today:e,timeZone:t,onSelect:r}){let[a,l]=(0,dt.useState)("event"),[s,o]=(0,dt.useState)(`${e.slice(0,4)}-01-01`),[i,p]=(0,dt.useState)(e),d=Je(n,`archive:${a}`,m=>n.itemsList({page:{cursor:m,limit:50},filters:{kinds:[a],task_statuses:[],archive:"archived",parent_task_id:null,roots_only:!1,undated_only:!1}})),g={start_date:s,end_date:i===""?"":ln(i,1),time_zone:t},b=mn(n,`archive:occurrences:${JSON.stringify(g)}`,()=>n.recurrenceList({range:g,limit:1e3,item_id:null,archive:"archived"}),a==="event"&&s!==""&&i!==""&&s<=i);return(0,nn.jsxs)("section",{className:"planning-archive-panel","aria-label":"\u5F52\u6863",children:[(0,nn.jsxs)("header",{className:"planning-section-header",children:[(0,nn.jsx)("fieldset",{className:"planning-view-segment","aria-label":"\u5F52\u6863\u7C7B\u578B",children:[["event","\u65E5\u7A0B"],["task","\u4EFB\u52A1"]].map(([m,N])=>(0,nn.jsx)("button",{type:"button","aria-pressed":a===m,onClick:()=>l(m),children:N},m))}),(0,nn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5237\u65B0\u5F52\u6863","aria-label":"\u5237\u65B0\u5F52\u6863",disabled:d.pending||b.pending,onClick:()=>{d.refresh(),b.refresh()},children:(0,nn.jsx)(Tn,{size:16})})]}),(0,nn.jsx)("ul",{className:"planning-record-list",children:d.data?.items.map(m=>(0,nn.jsx)(dl,{runtime:n,item:m,onSelect:r},m.item_id))}),d.pending?(0,nn.jsx)("p",{className:"planning-loading",children:"\u6B63\u5728\u8BFB\u53D6\u5F52\u6863\u2026"}):d.data?.items.length===0?(0,nn.jsxs)("p",{className:"planning-muted",children:["\u6682\u65E0\u5DF2\u5F52\u6863",a==="task"?"\u4EFB\u52A1":"\u5355\u6B21\u65E5\u7A0B"]}):null,d.error!==null?(0,nn.jsx)("p",{className:"planning-error",role:"alert",children:tn(d.error)}):null,d.data?.next_cursor!=null?(0,nn.jsx)("button",{type:"button",className:"planning-button",disabled:d.pending,onClick:d.loadMore,children:"\u663E\u793A\u66F4\u591A"}):null,a==="event"?(0,nn.jsxs)("section",{className:"planning-occurrence-history","aria-label":"\u91CD\u590D\u65E5\u7A0B\u5386\u53F2",children:[(0,nn.jsx)("h3",{children:"\u91CD\u590D\u65E5\u7A0B\u5386\u53F2"}),(0,nn.jsxs)("div",{className:"planning-filter-bar",children:[(0,nn.jsxs)("label",{children:["\u5F00\u59CB\u65E5\u671F",(0,nn.jsx)("input",{"aria-label":"\u5386\u53F2\u5F00\u59CB\u65E5\u671F",type:"date",value:s,onChange:m=>o(m.currentTarget.value)})]}),(0,nn.jsxs)("label",{children:["\u7ED3\u675F\u65E5\u671F",(0,nn.jsx)("input",{"aria-label":"\u5386\u53F2\u7ED3\u675F\u65E5\u671F",type:"date",min:s,value:i,onChange:m=>p(m.currentTarget.value)})]})]}),s===""||i===""||s>i?(0,nn.jsx)("p",{className:"planning-error",role:"alert",children:"\u8BF7\u586B\u5199\u6709\u6548\u5386\u53F2\u65E5\u671F\u8303\u56F4"}):null,(0,nn.jsx)("ul",{className:"planning-record-list",children:b.data?.occurrences.map(m=>(0,nn.jsx)(pl,{runtime:n,occurrence:m},m.occurrence_id))}),b.pending?(0,nn.jsx)("p",{className:"planning-loading",children:"\u6B63\u5728\u8BFB\u53D6\u5386\u53F2\u2026"}):b.data?.occurrences.length===0?(0,nn.jsx)("p",{className:"planning-muted",children:"\u8FD9\u6BB5\u65E5\u671F\u6682\u65E0\u91CD\u590D\u65E5\u7A0B\u5386\u53F2"}):null,b.data?.has_more?(0,nn.jsx)("p",{className:"planning-muted",children:"\u5386\u53F2\u7ED3\u679C\u8D85\u8FC7 1000 \u9879\uFF0C\u8BF7\u7F29\u5C0F\u65E5\u671F\u8303\u56F4\u7EE7\u7EED\u67E5\u770B\u3002"}):null,b.error!==null?(0,nn.jsx)("p",{className:"planning-error",role:"alert",children:tn(b.error)}):null]}):null]})}function dl({runtime:n,item:e,onSelect:t}){let[r,a]=(0,dt.useState)(!1),l=Mn(n),s=async()=>{let o=Cn();await l.execute({mutationId:o,operation:"item_delete",label:"\u5220\u9664\u5F52\u6863",send:()=>n.itemDelete({mutation_id:o,precondition:he(e)}),lookup:()=>n.operationGet({mutation_id:o})})};return(0,nn.jsxs)("li",{className:"planning-archive-row",children:[(0,nn.jsxs)("div",{className:"planning-archive-row-main",children:[(0,nn.jsx)("button",{type:"button",className:"planning-record",onClick:()=>t(e.item_id),children:(0,nn.jsxs)("span",{className:"planning-record-main",children:[(0,nn.jsx)("strong",{children:e.title}),(0,nn.jsx)("span",{children:e.kind==="task"?e.task_date??"\u65E0\u622A\u6B62\u65E5\u671F":_r(e.schedule)})]})}),(0,nn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5220\u9664\u5F52\u6863","aria-label":`\u5220\u9664\u5F52\u6863 ${e.title}`,disabled:l.frozen,onClick:()=>a(!0),children:(0,nn.jsx)(pe,{size:16})})]}),r?(0,nn.jsxs)("div",{className:"planning-confirm",children:[(0,nn.jsx)("p",{children:e.kind==="task"&&e.task_has_children?"\u5220\u9664\u8FD9\u4E2A\u4EFB\u52A1\u53CA\u5176\u6574\u652F\u5B50\u4EFB\u52A1\uFF1F\u6B64\u64CD\u4F5C\u4E0D\u53EF\u64A4\u9500\u3002":"\u5220\u9664\u8FD9\u9879\u5F52\u6863\uFF1F\u6B64\u64CD\u4F5C\u4E0D\u53EF\u64A4\u9500\u3002"}),(0,nn.jsxs)("div",{className:"planning-actions",children:[(0,nn.jsx)("button",{type:"button",className:"planning-button",disabled:l.frozen,onClick:()=>{a(!1),s()},children:"\u5220\u9664"}),(0,nn.jsx)("button",{type:"button",className:"planning-button",disabled:l.busy,onClick:()=>a(!1),children:"\u53D6\u6D88"})]})]}):null,(0,nn.jsx)(An,{state:l})]})}function pl({runtime:n,occurrence:e}){let[t,r]=(0,dt.useState)(!1),a=Mn(n),l=async()=>{let s=Cn();await a.execute({mutationId:s,operation:"planning.occurrence.change",label:"\u5220\u9664\u8FD9\u6B21\u65E5\u7A0B\u5386\u53F2",send:()=>n.occurrenceChange({mutation_id:s,series_id:e.series_id,occurrence_id:e.occurrence_id,expected_revision:e.revision,action:"delete",original_schedule:e.original_schedule,schedule:null}),lookup:()=>n.scheduleOperationGet({mutation_id:s})})};return(0,nn.jsxs)("li",{className:"planning-archive-row",children:[(0,nn.jsxs)("div",{className:"planning-archive-row-main",children:[(0,nn.jsxs)("span",{className:"planning-record-main",children:[(0,nn.jsx)("strong",{children:e.title}),(0,nn.jsx)("span",{children:_r(e.schedule)})]}),(0,nn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5220\u9664\u8FD9\u6B21\u5386\u53F2","aria-label":`\u5220\u9664\u8FD9\u6B21\u5386\u53F2 ${e.title}`,disabled:a.frozen,onClick:()=>r(!0),children:(0,nn.jsx)(pe,{size:16})})]}),t?(0,nn.jsxs)("div",{className:"planning-confirm",children:[(0,nn.jsx)("p",{children:"\u53EA\u5220\u9664\u8FD9\u6B21\u53D1\u751F\u7684\u5386\u53F2\uFF0C\u4E0D\u5F71\u54CD\u672A\u6765\u91CD\u590D\u65E5\u7A0B\u3002\u6B64\u64CD\u4F5C\u4E0D\u53EF\u64A4\u9500\u3002"}),(0,nn.jsxs)("div",{className:"planning-actions",children:[(0,nn.jsx)("button",{type:"button",className:"planning-button",disabled:a.frozen,onClick:()=>{r(!1),l()},children:"\u5220\u9664"}),(0,nn.jsx)("button",{type:"button",className:"planning-button",disabled:a.busy,onClick:()=>r(!1),children:"\u53D6\u6D88"})]})]}):null,(0,nn.jsx)(An,{state:a})]})}var Tr=E(_n());var ul="data-yichen-component-style";var la=new Map;function Rr(n,e){if(n.length<3||n.length>192||!/^[a-z0-9]+(?:[._-][a-z0-9]+)+$/u.test(n))throw new Error("component.style.invalid_id");if(e.length===0||new TextEncoder().encode(e).byteLength>262144)throw new Error("component.style.invalid_size");if(typeof document>"u")return()=>{};let t=la.get(n);if(t===void 0){let a=Array.from(document.head.querySelectorAll(`style[${ul}]`)).find(s=>s.dataset.yichenComponentStyle===n),l=a??document.createElement("style");if(a!==void 0&&a.textContent!==e)throw new Error("component.style.content_mismatch");a===void 0&&(l.dataset.yichenComponentStyle=n,l.textContent=e,document.head.append(l)),t={cssText:e,element:l,references:0},la.set(n,t)}else if(t.cssText!==e)throw new Error("component.style.content_mismatch");t.references+=1;let r=!1;return()=>{if(r)return;r=!0;let a=la.get(n);a===t&&(a.references-=1,!(a.references>0)&&(la.delete(n),a.element.remove()))}}var Cr=`.planning-page,
.planning-sidebar,
.planning-editor {
  --planning-event-color: #357a98;
  --planning-task-color: #5b8663;
  --planning-finance-color: #aa7441;
  color: var(--color-text-primary);
  font-size: 13px;
  line-height: 1.5;
  letter-spacing: 0;
}

.planning-budget-summary { margin: 10px 0 16px; padding: 12px; background: color-mix(in srgb, #477ba4 10%, var(--color-surface-panel)); border-block: 1px solid color-mix(in srgb, #477ba4 23%, var(--color-border-subtle)); }
.planning-budget-period, .planning-budget-summary-heading, .planning-budget-default-editor, .planning-budget-date-range, .planning-budget-year { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; }
.planning-budget-period { padding-bottom: 10px; border-bottom: 1px solid var(--color-border-subtle); }
.planning-budget-period > input, .planning-budget-year { flex: 1 1 135px; min-width: 0; }
.planning-budget-period :is(input, select) { max-width: 100%; min-width: 0; }
.planning-budget-page :is(input, select) { font: inherit; color: var(--color-text-primary); background: var(--color-surface-input); border: 1px solid var(--color-border-default); border-radius: 4px; min-height: 40px; padding: 6px; box-sizing: border-box; }
.planning-budget-date-range { flex: 1 1 100%; }
.planning-budget-date-range input { flex: 1 1 125px; width: 0; }
.planning-budget-year select { flex: 1; width: 0; }
.planning-budget-summary-heading { justify-content: space-between; padding-top: 10px; }
.planning-budget-summary-heading h3, .planning-budget-categories h3 { margin: 0; font-size: 13px; }
.planning-budget-summary-heading .planning-text-button { display: inline-flex; align-items: center; gap: 4px; }
.planning-budget-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 12px; margin: 12px 0; font-variant-numeric: tabular-nums; }
.planning-budget-metrics > div { min-width: 0; padding-left: 8px; border-left: 3px solid currentColor; }
.planning-budget-metrics dt { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; font-size: 11px; }
.planning-budget-metrics dt small { font-size: 11px; font-weight: 600; }
.planning-budget-metrics dd { margin: 3px 0 0; font-size: 17px; line-height: 1.4; font-weight: 650; overflow-wrap: anywhere; }
.planning-budget-metrics .is-total { color: #315f8a; }
.planning-budget-metrics .is-allocated { color: #956013; }
.planning-budget-metrics .is-remaining { color: #286d50; }
.planning-budget-metrics .is-over { color: var(--color-danger-text); }
.planning-budget-metrics .is-actual { color: #7c517e; }
.planning-budget-metrics .planning-budget-unset { font-size: 13px; font-weight: 500; }
.planning-budget-meter { height: 5px; overflow: hidden; background: color-mix(in srgb, #477ba4 18%, var(--color-surface-panel)); }
.planning-budget-meter > span { display: block; height: 100%; background: #a37a32; }
.planning-budget-period-note { margin: 8px 0 0; font-size: 11px; color: var(--color-text-secondary); }
.planning-budget-default-editor { padding: 10px 0; }
.planning-budget-default-editor label { display: grid; gap: 4px; flex: 1 1 145px; min-width: 0; font-size: 11px; }
.planning-budget-default-editor input { min-width: 0; width: 100%; box-sizing: border-box; }
.planning-budget-categories { padding: 0 0 14px; border-bottom: 1px solid var(--color-border-subtle); }
.planning-budget-categories ul { display: grid; gap: 8px; margin: 10px 0 0; padding: 0; list-style: none; }
.planning-budget-categories li { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; font-size: 12px; }
.planning-budget-categories li > strong { margin-left: auto; font-variant-numeric: tabular-nums; }
.planning-budget-categories li > span:last-child:not(:first-child) { color: var(--color-text-secondary); }
.planning-budget-details { padding-top: 12px; }
.planning-budget-details h3 small { font-size: 11px; color: var(--color-text-secondary); font-weight: 400; }
.planning-budget-filters { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; padding: 10px 0; }
.planning-budget-filters > label { display: grid; gap: 4px; flex: 1 1 120px; min-width: 0; font-size: 11px; }
.planning-budget-filters :is(input, select) { max-width: 100%; min-width: 0; }
.planning-budget-record { align-items: flex-start; gap: 8px; margin-bottom: 5px; border-radius: 6px; }
.planning-budget-record .planning-record-meta { display: flex; gap: 4px 8px; align-items: center; flex-wrap: wrap; }
.planning-budget-record .planning-money { flex: 0 0 auto; }
.planning-budget-record .planning-money small { white-space: nowrap; }
.planning-chart-time-controls, .planning-chart-year-picker, .planning-chart-granularity { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; }
.planning-chart-time-controls > :is(input, select), .planning-chart-year-picker { flex: 1 1 130px; min-width: 0; }
.planning-chart-year-picker > select { flex: 1; min-width: 0; width: 0; }
.planning-chart-granularity { flex: 1 1 100%; font-size: 11px; }
.planning-chart-granularity button { min-height: 32px; }
.planning-chart-axis-label { font-size: 11px; color: var(--color-text-secondary); }
@media (prefers-color-scheme: dark) {
  .planning-budget-metrics .is-total { color: #a4caed; }
  .planning-budget-metrics .is-allocated { color: #e9c38a; }
  .planning-budget-metrics .is-remaining { color: #99d6b3; }
  .planning-budget-metrics .is-actual { color: #dcb4dc; }
  .planning-budget-metrics .is-over { color: var(--color-danger-text); }
}

.planning-page {
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: auto;
  background: var(--system-page-surface);
}

.planning-page *,
.planning-sidebar *,
.planning-editor * {
  box-sizing: border-box;
}

.planning-page h1,
.planning-page h2,
.planning-sidebar h2,
.planning-sidebar h3,
.planning-editor h2 {
  margin: 0;
  font-weight: 600;
  line-height: 1.4;
}
.planning-page h1 {
  font-size: 19px;
}
.planning-page h2,
.planning-sidebar h2,
.planning-editor h2 {
  font-size: 14px;
}
.planning-sidebar h3 {
  font-size: 12px;
}

:where(.planning-page, .planning-sidebar, .planning-editor) button,
:where(.planning-page, .planning-sidebar, .planning-editor) input,
:where(.planning-page, .planning-sidebar, .planning-editor) select,
:where(.planning-page, .planning-sidebar, .planning-editor) textarea {
  font: inherit;
  color: inherit;
  letter-spacing: 0;
}

.planning-page button,
.planning-sidebar button,
.planning-editor button {
  cursor: pointer;
}
.planning-page button:disabled,
.planning-sidebar button:disabled,
.planning-editor button:disabled {
  cursor: default;
  opacity: 0.55;
}
.planning-page button:focus-visible,
.planning-sidebar button:focus-visible,
.planning-editor button:focus-visible,
.planning-page input:focus-visible,
.planning-page select:focus-visible,
.planning-sidebar input:focus-visible,
.planning-editor input:focus-visible,
.planning-editor select:focus-visible,
.planning-editor textarea:focus-visible {
  outline: 2px solid var(--color-accent-focus);
  outline-offset: 2px;
}

.planning-page-heading,
.planning-section-header,
.planning-editor-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}
.planning-page-heading {
  padding: 16px 20px 12px;
}
.planning-create-actions,
.planning-actions,
.planning-date-controls,
.planning-filter-bar,
.planning-calendar-toolbar,
.planning-editor-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.planning-create-actions select,
.planning-filter-bar select,
.planning-date-controls input {
  min-height: 32px;
  max-width: 100%;
  border: 1px solid var(--color-border-subtle);
  border-radius: 4px;
  padding: 4px 8px;
  background: var(--color-surface-input);
}

.planning-button,
.planning-icon-button,
.planning-text-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  border: 1px solid var(--color-border-subtle);
  border-radius: 4px;
  padding: 5px 10px;
  background: var(--color-surface-raised);
  white-space: normal;
  overflow-wrap: anywhere;
}
.planning-button:hover:not(:disabled),
.planning-icon-button:hover:not(:disabled) {
  background: var(--color-surface-control-hover);
}
.planning-button--primary {
  background: var(--color-accent-fill);
  color: var(--color-text-on-accent);
  border-color: var(--color-accent-fill);
}
.planning-button--primary:hover:not(:disabled) {
  background: var(--color-accent-strong);
}
.planning-icon-button {
  width: 32px;
  height: 32px;
  min-width: 32px;
  flex: 0 0 32px;
  padding: 0;
}
.planning-icon-button svg {
  flex: none;
}
.planning-text-button {
  padding: 2px 0;
  min-height: 28px;
  border: 0;
  background: transparent;
  color: var(--color-accent-text);
}
.planning-text-button:hover:not(:disabled) {
  text-decoration: underline;
}

.planning-page-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 0 20px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-page-tabs button {
  min-height: 38px;
  padding: 6px 2px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
}
.planning-page-tabs button[aria-current="page"] {
  color: var(--color-accent-text);
  border-bottom-color: var(--color-accent-focus);
  font-weight: 600;
}
.planning-calendar-toolbar {
  justify-content: space-between;
  padding: 14px 20px 8px;
}
.planning-date-controls h2 {
  overflow-wrap: anywhere;
}
.planning-date-controls input {
  width: 142px;
}
.planning-view-segment {
  margin: 0;
  padding: 0;
  min-width: 0;
  display: flex;
  border: 1px solid var(--color-border-default);
  border-radius: 4px;
  overflow: hidden;
  flex-shrink: 0;
}
.planning-view-segment button {
  min-width: 35px;
  min-height: 30px;
  padding: 3px 8px;
  border: 0;
  border-right: 1px solid var(--color-border-subtle);
  background: var(--color-surface-raised);
}
.planning-view-segment button:last-child {
  border-right: 0;
}
.planning-view-segment button[aria-pressed="true"] {
  background: var(--color-surface-selected);
  color: var(--color-accent-text);
}
.planning-filter-bar {
  padding: 8px 20px;
  color: var(--color-text-secondary);
}
.planning-filter-bar label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.planning-filter-bar input[type="checkbox"] {
  accent-color: var(--color-accent-fill);
  margin: 0;
}
.planning-time-zone {
  margin-left: auto;
  font-size: 12px;
  overflow-wrap: anywhere;
}

.planning-calendar-layout {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  min-width: 0;
  padding: 8px 20px 20px;
}
.planning-calendar-scroll {
  flex: 1 1 480px;
  min-width: 0;
  position: relative;
  overflow: auto;
}
.planning-calendar {
  display: grid;
  min-width: 0;
  border-top: 1px solid var(--color-border-subtle);
  border-left: 1px solid var(--color-border-subtle);
  background: var(--color-surface-raised);
}
.planning-calendar--week {
  grid-template-columns: repeat(7, minmax(130px, 1fr));
  min-width: 910px;
}
.planning-calendar--day {
  grid-template-columns: minmax(0, 1fr);
}
.planning-calendar--month {
  grid-template-columns: repeat(7, minmax(92px, 1fr));
  min-width: 644px;
}
.planning-calendar-day {
  min-width: 0;
  border-right: 1px solid var(--color-border-subtle);
  border-bottom: 1px solid var(--color-border-subtle);
  min-height: 230px;
}
.planning-calendar--month .planning-calendar-day {
  display: flex;
  flex-direction: column;
  height: 252px;
  min-height: 252px;
}
.planning-calendar--day .planning-calendar-day {
  min-height: 360px;
}
.planning-calendar-day > header {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px;
  min-height: 49px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-day-heading {
  display: grid;
  gap: 3px;
  align-items: start;
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  flex: 1;
  text-align: left;
}
.planning-day-heading > span:first-child {
  font-size: 11px;
  color: var(--color-text-secondary);
}
.planning-day-heading strong {
  font-size: 12px;
}
.planning-calendar-day > header { position: relative; padding: 6px; }
.planning-day-gregorian { white-space: nowrap; font-variant-numeric: tabular-nums; }
.planning-day-lunar { font-size: 10px; color: var(--color-text-secondary); padding-right: 22px; }
.planning-calendar--month .planning-day-gregorian { font-size: 9px; font-weight: 600; }
.planning-calendar--month .planning-day-lunar { font-size: 9px; }
.planning-day-add {
  width: 25px;
  min-width: 25px;
  height: 25px;
  min-height: 25px;
  flex-basis: 25px;
  border: 0;
  background: transparent;
  position: absolute;
  right: 3px;
  bottom: 3px;
}
.planning-today-mark {
  font-size: 10px;
  color: var(--color-accent-text);
}
.planning-calendar-day.is-today > header {
  background: var(--color-accent-surface);
}
.planning-calendar-day.is-selected {
  outline: 1px solid var(--color-accent-border);
  outline-offset: -1px;
}
.planning-calendar-day.is-drop-target {
  outline: 2px solid var(--color-accent-focus);
  outline-offset: -2px;
  background: var(--color-accent-surface);
}
.planning-calendar-day.is-outside > header {
  color: var(--color-text-muted);
  background: var(--color-surface-panel);
}
.planning-calendar-entries {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
}
.planning-calendar--month .planning-calendar-entries {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}
:where(.planning-calendar--month) .planning-calendar-entry {
  flex: 0 0 auto;
}
.planning-calendar-entry {
  display: block;
  min-width: 0;
  width: 100%;
  text-align: left;
  padding: 6px 7px;
  border: 0;
  border-left: 3px solid var(--planning-event-color);
  border-radius: 3px;
  background: color-mix(
    in srgb,
    var(--planning-event-color) 8%,
    var(--color-surface-content)
  );
}
.planning-calendar-entry--task {
  border-left-color: var(--planning-task-color);
  background: color-mix(
    in srgb,
    var(--planning-task-color) 8%,
    var(--color-surface-content)
  );
}
.planning-entry-heading {
  display: flex;
  gap: 5px;
  min-width: 0;
  align-items: flex-start;
}
.planning-entry-heading svg {
  flex: none;
  margin-top: 2px;
}
.planning-entry-title {
  overflow-wrap: anywhere;
  font-size: 12px;
}
.planning-entry-meta {
  display: flex;
  gap: 7px;
  justify-content: space-between;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--color-text-secondary);
  padding-top: 3px;
}
.planning-entry-meta > span {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}
.planning-calendar-entry.is-complete .planning-entry-title,
.planning-record.is-complete strong,
.planning-task-row.is-complete .planning-task-content strong {
  text-decoration: line-through;
  color: var(--color-text-muted);
}
.planning-calendar-empty {
  padding: 8px 0;
  color: var(--color-text-muted);
  font-size: 12px;
}
.planning-load-more {
  display: flex;
  margin: 12px auto;
}
.planning-loading {
  position: absolute;
  top: 65px;
  left: 12px;
  margin: 0;
  background: var(--color-surface-raised);
  color: var(--color-text-secondary);
}

.planning-list-panel {
  padding: 16px 20px;
  min-width: 0;
}
:where(.planning-calendar-layout.with-inbox) > .planning-list-panel {
  flex: 0 1 260px;
  min-width: min(100%, 240px);
  padding: 0 0 0 16px;
}
.planning-section-header {
  min-height: 32px;
  margin-bottom: 10px;
}
.planning-record-list {
  margin: 0;
  padding: 0;
  list-style: none;
}
.planning-record-list > li {
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-record {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-width: 0;
  padding: 12px 2px;
  text-align: left;
  border: 0;
  background: transparent;
}
.planning-record:hover {
  background: var(--color-surface-control-hover);
}
.planning-record-icon {
  flex: none;
  display: flex;
}
.planning-record--event .planning-record-icon {
  color: var(--planning-event-color);
}
.planning-task-tree {
  list-style: none;
  margin: 0;
  padding: 0;
}
.planning-task-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 9px 0;
}
.planning-task-row.is-selected {
  background: var(--color-surface-selected);
}
.planning-task-expand,
.planning-task-expand-space {
  width: 24px;
  height: 28px;
  min-width: 24px;
  flex: 0 0 24px;
}
.planning-task-expand {
  border: 0;
  background: transparent;
}
.planning-task-checkbox,
.planning-task-parent-icon {
  flex: none;
  margin: 0;
  color: var(--planning-task-color);
  accent-color: var(--planning-task-color);
}
.planning-task-checkbox {
  width: 15px;
  height: 15px;
}
.planning-task-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 3px 0;
  border: 0;
  background: transparent;
  text-align: left;
}
.planning-task-content strong {
  overflow-wrap: anywhere;
  font-size: 13px;
  font-weight: 500;
}
.planning-task-content span {
  color: var(--color-text-secondary);
  font-size: 11px;
}
.planning-task-progress {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: none;
  width: 54px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--planning-task-color);
}
.planning-task-progress b {
  font-weight: 500;
  text-align: right;
}
.planning-task-progress > span {
  display: block;
  width: 100%;
  height: 3px;
  background: var(--color-border-subtle);
  overflow: hidden;
  border-radius: 2px;
}
.planning-task-progress i {
  display: block;
  height: 100%;
  background: var(--planning-task-color);
}
.planning-task-children {
  margin-left: 24px;
  padding-left: 8px;
  border-left: 1px solid var(--color-border-subtle);
}
.planning-agenda {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.planning-agenda-day {
  padding: 14px 0;
  border-top: 1px solid var(--color-border-subtle);
}
.planning-agenda-day > header,
.planning-agenda-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.planning-agenda-day > header {
  justify-content: space-between;
  margin-bottom: 8px;
}
.planning-agenda-day h2 > span {
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 400;
}
.planning-agenda-day > ul {
  list-style: none;
  margin: 0;
  padding: 0;
}
.planning-agenda-entry {
  border-left: 3px solid var(--planning-event-color);
  padding: 4px 0 4px 9px;
  margin-bottom: 6px;
}
.planning-agenda-entry--task {
  border-left-color: var(--planning-task-color);
}
.planning-agenda-title {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  min-width: 0;
  padding: 6px 0;
  border: 0;
  background: transparent;
  text-align: left;
}
.planning-agenda-title svg {
  flex: none;
  color: var(--planning-event-color);
}
.planning-agenda-entry--task svg {
  color: var(--planning-task-color);
}
.planning-agenda-title strong {
  flex: 1 1 140px;
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 500;
}
.planning-agenda-title > span {
  font-size: 11px;
  color: var(--color-text-secondary);
}
.planning-agenda-title .is-expanded {
  transform: rotate(90deg);
}
.planning-agenda-detail p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--color-text-secondary);
  margin: 8px 0;
}
.planning-record-main {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
}
.planning-record-main strong {
  font-size: 13px;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.planning-record-main > span {
  font-size: 12px;
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
}
.planning-list-panel--compact .planning-record {
  gap: 8px;
}
.planning-empty,
.planning-muted {
  color: var(--color-text-secondary);
  margin: 8px 0;
  font-size: 12px;
}
.planning-error {
  color: var(--color-danger-text);
  overflow-wrap: anywhere;
  margin: 8px 0;
  font-size: 12px;
}
.planning-page-error {
  margin: 4px 20px;
}
.planning-notice,
.planning-confirm {
  padding: 10px 12px;
  border-left: 3px solid var(--color-warning-border);
  background: var(--color-surface-panel);
  overflow-wrap: anywhere;
}
.planning-notice .planning-text-button {
  display: flex;
}
.planning-confirm p {
  margin: 0 0 8px;
}

.planning-editor-layer {
  display: contents;
}
.planning-editor {
  display: flex;
  flex-direction: column;
  position: fixed;
  inset: 0;
  margin: auto;
  padding: 0;
  width: min(540px, calc(100vw - 32px));
  max-height: calc(100dvh - 32px);
  min-width: 0;
  border: 1px solid var(--color-border-default);
  border-radius: 6px;
  background: var(--color-surface-content);
  box-shadow: var(--shadow-system-layer);
  overflow: hidden;
}
.planning-editor:not([open]) {
  display: none;
}
.planning-editor-parent,
.planning-task-state {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
}
.planning-kind-label--event {
  color: var(--planning-event-color);
}
.planning-kind-label--task {
  color: var(--planning-task-color);
}
.planning-editor::backdrop {
  background: var(--overlay-subpage);
}
.planning-editor-header {
  padding: 14px 18px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-kind-label {
  display: block;
  color: var(--color-text-secondary);
  font-size: 11px;
  margin-bottom: 2px;
}
.planning-editor-form {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.planning-editor-body {
  padding: 16px 18px;
  overflow: auto;
  min-height: 0;
}
.planning-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0 0 12px;
  min-width: 0;
  color: var(--color-text-secondary);
}
.planning-field input,
.planning-field select,
.planning-field textarea {
  width: 100%;
  min-width: 0;
  min-height: 34px;
  padding: 6px 8px;
  border: 1px solid var(--color-border-default);
  border-radius: 4px;
  background: var(--color-surface-input);
  color: var(--color-text-primary);
}
.planning-field textarea {
  resize: vertical;
  min-height: 90px;
}
.planning-field input:disabled,
.planning-field select:disabled,
.planning-field textarea:disabled {
  background: var(--color-surface-panel);
}
.planning-fields {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
}
.planning-fields > legend {
  font-size: 12px;
  color: var(--color-text-secondary);
  padding: 0;
  margin-bottom: 8px;
}
.planning-field-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 185px), 1fr));
  gap: 0 12px;
}
.planning-field--wide {
  grid-column: 1 / -1;
}
.planning-advanced {
  border-top: 1px solid var(--color-border-subtle);
  padding-top: 8px;
}
.planning-advanced summary {
  padding: 3px 0 10px;
  color: var(--color-text-secondary);
  cursor: pointer;
}
.planning-repeat-panel summary {
  display: flex;
  align-items: center;
  gap: 6px;
}
.planning-weekday-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  border: 0;
  padding: 0 0 12px;
  margin: 0;
}
.planning-weekday-fields legend {
  color: var(--color-text-secondary);
  font-size: 12px;
  margin-bottom: 6px;
}
.planning-weekday-fields label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.planning-weekday-fields input {
  accent-color: var(--color-accent-fill);
}
.planning-repeat-date-list {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.planning-repeat-date-list > .planning-field {
  flex: 1 1 150px;
  margin: 0;
}
.planning-repeat-date-list > .planning-icon-button {
  align-self: flex-end;
}
.planning-repeat-date-list ul {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  flex-basis: 100%;
  list-style: none;
  padding: 0;
  margin: 0;
}
.planning-repeat-date-list li {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding-left: 7px;
  border: 1px solid var(--color-border-subtle);
  border-radius: 4px;
  font-size: 12px;
}
.planning-repeat-date-list li .planning-icon-button {
  min-width: 25px;
  width: 25px;
  height: 25px;
  min-height: 25px;
  flex-basis: 25px;
  border: 0;
  background: transparent;
}
.planning-preview-list {
  margin: 12px 0;
  padding-left: 20px;
  font-size: 12px;
  color: var(--color-text-secondary);
}
.planning-preview-list li {
  margin: 4px 0;
}
.planning-editor-actions {
  padding: 12px 18px;
  border-top: 1px solid var(--color-border-subtle);
  background: var(--color-surface-panel);
}
.planning-editor-actions > .planning-icon-button:last-child {
  margin-left: auto;
}
.planning-time-choice {
  border: 1px solid var(--color-warning-border);
  border-radius: 4px;
  margin: 10px 0;
  padding: 8px 12px;
}
.planning-time-choice label {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 0;
}
.planning-uncertain code {
  display: block;
  font-size: 11px;
  overflow-wrap: anywhere;
  margin: 8px 0;
}
.planning-sidebar {
  min-width: 0;
  padding: 12px;
}
.planning-sidebar .planning-section-header {
  margin-bottom: 8px;
}
.planning-pending-operations {
  padding: 12px 20px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-pending-operations h3 {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
}
.planning-pending-operation {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 8px 0;
}
.planning-pending-operation code {
  overflow-wrap: anywhere;
  font-size: 11px;
}
.planning-sidebar .planning-pending-operations {
  padding: 10px 0;
}

.planning-calendar-entry.is-skipped {
  opacity: 0.65;
}
.planning-calendar-finance {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: calc(100% - 16px);
  margin: 6px 8px 8px;
  padding: 6px 0;
  border: 0;
  border-top: 1px solid var(--color-border-subtle);
  background: transparent;
  text-align: left;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  flex: none;
  color: var(--planning-finance-color);
}
.planning-calendar-finance:hover {
  color: var(--color-accent-text);
}
.planning-finance-totals {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 32px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-currency-summary {
  display: grid;
  grid-template-columns: auto auto;
  gap: 4px 18px;
  min-width: 0;
  font-variant-numeric: tabular-nums;
}
.planning-currency-summary > strong {
  grid-column: 1 / -1;
  font-size: 12px;
}
.planning-currency-summary span {
  color: var(--color-text-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.planning-finance-section-heading {
  padding: 16px 20px 0;
}
.planning-finance-panel { container-type: inline-size; padding: 0 20px 20px; }
.planning-finance-panel .planning-finance-section-heading { padding-right: 0; padding-left: 0; }
.planning-finance-panel .planning-finance-totals { padding-right: 0; padding-left: 0; margin-bottom: 16px; }
.planning-finance-filters .planning-filter-bar { padding: 8px 0; gap: 10px; }
.planning-finance-filters label { flex-direction: column; align-items: stretch; font-size: 11px; min-width: 0; }
.planning-finance-filters input, .planning-finance-filters select { min-width: 0; width: 100%; min-height: 32px; }
.planning-finance-detail-filters { display: grid; grid-template-columns: minmax(100px, 1fr) minmax(130px, 1.5fr) repeat(3, minmax(85px, 1fr)); }
.planning-finance-detail-filters .planning-field { margin: 0; }
.planning-finance-range-label { margin: 4px 0 10px; font-size: 11px; color: var(--color-text-secondary); font-variant-numeric: tabular-nums; }
.planning-finance-split { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(280px, 1fr); gap: 20px; align-items: start; }
.planning-finance-split .planning-finance-rows { padding: 0; overflow: visible; }
.planning-finance-split .planning-record { flex-wrap: wrap; gap: 8px; }
.planning-finance-split .planning-record-main { flex: 1 1 160px; }
.planning-finance-split .planning-money { flex: 0 1 auto; max-width: 100%; overflow-wrap: anywhere; }
.planning-finance-chart-region { min-width: 0; border-left: 1px solid var(--color-border-subtle); padding-left: 20px; }
.planning-finance-chart-region h3, .planning-occurrence-history h3 { margin: 0; font-size: 13px; }
.planning-chart-controls { display: flex; align-items: center; gap: 6px; }
.planning-chart-controls select { width: 72px; min-height: 30px; }
.planning-chart-canvas { position: relative; height: 260px; min-width: 0; margin-top: 12px; }
.planning-chart-canvas canvas { width: 100%; height: 100%; color: var(--color-text-secondary); }
.planning-chart-basis { font-size: 11px; color: var(--color-text-secondary); line-height: 1.5; }
.planning-chart-legend { list-style: none; padding: 0; margin: 12px 0; display: grid; gap: 6px; font-size: 11px; }
.planning-chart-legend li { display: flex; gap: 6px; align-items: baseline; min-width: 0; }
.planning-chart-legend li > span:first-child { flex: 0 0 8px; width: 8px; height: 8px; border-radius: 2px; }
.planning-chart-legend li > span:nth-child(2) { overflow-wrap: anywhere; }
.planning-chart-legend b { margin-left: auto; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.planning-finance-pagination, .planning-analysis-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 14px; font-size: 12px; }
.planning-analysis-actions { border-top: 1px solid var(--color-border-subtle); padding-top: 14px; }
.planning-finance-overview-summary { display: flex; flex-wrap: wrap; gap: 12px 20px; margin: 12px 0 20px; font-size: 12px; font-variant-numeric: tabular-nums; }
.planning-finance-overview-charts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
.planning-finance-overview-charts .planning-finance-chart-region:first-child { border-left: 0; padding-left: 0; }
.planning-archive-panel { padding: 16px 20px; }
.planning-archive-row-main { display: flex; align-items: center; gap: 10px; min-width: 0; padding: 10px 0; }
.planning-archive-row-main > .planning-record { padding: 0; flex: 1; }
.planning-archive-row-main > .planning-record-main { flex: 1; }
.planning-occurrence-history { border-top: 1px solid var(--color-border-subtle); margin-top: 24px; padding-top: 16px; }
.planning-occurrence-history .planning-filter-bar { padding: 10px 0; }
.planning-sidebar-create-actions { display: flex; flex-wrap: wrap; gap: 6px; padding-bottom: 12px; }
.planning-sidebar-create-actions .planning-button { flex: 1 1 auto; }
.planning-task-tree-dialog { width: min(720px, calc(100vw - 32px)); }
.planning-task-tree-dialog h2 { font-size: 15px; margin: 0; overflow-wrap: anywhere; }
.planning-task-tree-body { overflow: auto; min-height: 0; padding: 14px 18px; }
.planning-task-editor-tree { list-style: none; padding: 0; margin: 0; }
.planning-task-editor-node { min-width: 0; }
.planning-task-editor-node[hidden] { display: none; }
.planning-task-editor-node > details > summary { cursor: pointer; padding: 10px 0; border-bottom: 1px solid var(--color-border-subtle); font-size: 13px; overflow-wrap: anywhere; }
.planning-task-editor-node summary > span { margin-left: 12px; color: var(--color-text-secondary); font-size: 11px; }
.planning-task-deep-parent { display: block; margin-top: 4px; color: var(--color-text-secondary); font-size: 11px; font-weight: 400; }
.planning-task-node-fields { padding: 12px 0 16px; min-width: 0; }
.planning-task-node-fields .planning-actions { flex-wrap: wrap; }
.planning-task-node-fields .planning-field textarea { resize: vertical; }
.planning-editor-footer { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px; padding: 12px 18px; border-top: 1px solid var(--color-border-subtle); }
@container (max-width: 650px) {
  .planning-finance-split, .planning-finance-overview-charts { grid-template-columns: minmax(0, 1fr); }
  .planning-finance-chart-region { border-left: 0; border-top: 1px solid var(--color-border-subtle); padding: 16px 0 0; }
  .planning-finance-detail-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .planning-finance-section-heading { flex-wrap: wrap; }
}
.planning-finance-rows {
  padding: 0 20px 20px;
}
.planning-money {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 0 1 200px;
  min-width: 0;
  text-align: right;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.planning-money > span,
.planning-money small {
  color: var(--color-text-secondary);
  font-size: 11px;
}
.planning-money.is-income {
  color: #367257;
}
.is-budget-exceeded .planning-money {
  color: var(--color-danger-text);
}
.planning-check-field {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 10px 0;
}
.planning-check-field input,
.planning-sidebar-capture-options input {
  accent-color: var(--color-accent-fill);
  margin: 0;
}
.planning-settings {
  padding: 20px;
  max-width: 720px;
}
.planning-settings-section {
  padding: 4px 0 20px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--color-border-subtle);
}
.planning-settings-section > h2 {
  margin-bottom: 14px;
}
.planning-settings-section .planning-field {
  max-width: 320px;
}
.planning-sidebar-finance-capture {
  margin: 0 0 14px;
}
.planning-sidebar-finance-capture summary {
  display: flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  min-height: 28px;
  color: var(--color-text-secondary);
}
.planning-sidebar-finance-capture .planning-quick-capture {
  margin-bottom: 0;
}
.planning-quick-currency {
  align-self: center;
  flex: none;
  font-size: 11px;
  color: var(--color-text-secondary);
}
.planning-sidebar-capture-options {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
}
.planning-sidebar-capture-options > label {
  display: flex;
  align-items: center;
  gap: 4px;
}

@media (max-width: 600px) {
  .planning-page-heading {
    padding: 12px;
  }
  .planning-page-tabs {
    padding: 0 12px;
  }
  .planning-calendar-toolbar {
    padding: 12px 12px 4px;
  }
  .planning-filter-bar {
    padding: 8px 12px;
  }
  .planning-date-controls h2 {
    flex-basis: 100%;
    order: -1;
  }
  .planning-calendar-layout {
    padding: 8px 12px 12px;
  }
  .planning-calendar--week {
    grid-template-columns: minmax(0, 1fr);
    min-width: 0;
  }
  .planning-calendar--week .planning-calendar-day {
    min-height: 120px;
  }
  .planning-list-panel {
    padding: 12px;
  }
  .planning-finance-totals,
  .planning-settings {
    padding: 12px;
  }
  .planning-finance-section-heading {
    padding: 12px 12px 0;
    flex-wrap: wrap;
  }
  .planning-finance-rows {
    padding: 0 12px 12px;
  }
  .planning-money {
    flex-basis: 110px;
    font-size: 12px;
  }
  :where(.planning-calendar-layout.with-inbox) > .planning-list-panel {
    flex: 1 1 100%;
    padding: 16px 0 0;
  }
  .planning-time-zone {
    margin-left: 0;
  }
  .planning-editor {
    width: min(540px, calc(100vw - 16px));
    max-height: calc(100dvh - 16px);
  }
}
`;var Nr=`.planning-sidebar .planning-sidebar-section {
  display: grid;
  gap: 8px;
  min-width: 0;
  border-bottom: 1px solid var(--color-border-subtle);
  padding: 14px 0;
}
.planning-sidebar-section-heading,
.planning-sidebar-section-heading h3,
.planning-sidebar-tile-heading,
.planning-sidebar-money-row,
.planning-sidebar-money-row > span,
.planning-sidebar-day-link {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.planning-sidebar-section-heading,
.planning-sidebar-tile-heading,
.planning-sidebar-money-row,
.planning-sidebar-day-link {
  justify-content: space-between;
}
.planning-sidebar-section-heading h3 {
  font-size: 13px;
  margin: 0;
}
.planning-sidebar-section-heading > time,
.planning-sidebar-tile-heading small,
.planning-sidebar-note,
.planning-sidebar-money-heading,
.planning-sidebar-budget-period {
  color: var(--color-text-secondary);
  font-size: 11px;
  overflow-wrap: anywhere;
}
.planning-sidebar-tiles {
  display: grid;
  gap: 7px;
  min-width: 0;
}
.planning-sidebar .planning-sidebar-tile {
  --planning-tile-color: var(--planning-event-color, #357a98);
  display: flex;
  width: 100%;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
  border: 1px solid var(--color-border-subtle);
  border-left: 3px solid var(--planning-tile-color);
  border-radius: 6px;
  padding: 9px 10px;
  background: var(--color-surface-panel);
  text-align: left;
  transition:
    border-color 120ms ease,
    background-color 120ms ease;
}
.planning-sidebar .planning-sidebar-tile.is-task {
  --planning-tile-color: var(--planning-task-color, #5b8663);
}
.planning-sidebar .planning-sidebar-tile.is-finance,
.planning-sidebar .planning-sidebar-budget,
.planning-sidebar .planning-sidebar-money {
  --planning-tile-color: var(--planning-finance-color, #aa7441);
}
.planning-sidebar .planning-sidebar-tile:hover {
  border-color: var(--planning-tile-color);
  background: color-mix(
    in srgb,
    var(--planning-tile-color) 5%,
    var(--color-surface-panel)
  );
}
.planning-sidebar-tile-heading {
  width: 100%;
  align-items: flex-start;
}
.planning-sidebar-tile-heading strong,
.planning-sidebar-item-title {
  font-size: 12px;
  font-weight: 600;
  min-width: 0;
  overflow-wrap: anywhere;
}
.planning-sidebar-tile-heading b {
  flex: 0 0 auto;
  color: var(--planning-tile-color);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.planning-sidebar-note {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.5;
}
.planning-sidebar-progress,
.planning-sidebar-money-bar {
  display: block;
  width: 100%;
  height: 5px;
  flex: 0 0 5px;
  overflow: hidden;
  border-radius: 3px;
  background: var(--color-border-subtle);
}
.planning-sidebar-progress > i,
.planning-sidebar-money-bar > i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--planning-tile-color);
}
.planning-sidebar-money-row {
  width: 100%;
  flex-wrap: wrap;
  gap: 2px 6px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.planning-sidebar-money-row b {
  font-weight: 500;
  overflow-wrap: anywhere;
}
.planning-sidebar-money-row.is-income,
.planning-sidebar-money-bar.is-income > i {
  color: var(--planning-task-color, #5b8663);
}
.planning-sidebar-money-bar.is-income > i {
  background: var(--planning-task-color, #5b8663);
}
.planning-sidebar-money-bar.is-expense > i {
  background: var(--planning-finance-color, #aa7441);
}
.planning-sidebar .planning-sidebar-budget.is-exceeded {
  --planning-tile-color: var(--color-text-danger, #b64b52);
}
.planning-sidebar .planning-sidebar-day-link {
  width: 100%;
  border: 0;
  padding: 2px 0;
  background: transparent;
  color: var(--color-text-secondary);
  text-align: left;
  font-size: 11px;
}
.planning-sidebar-day-link svg {
  flex: 0 0 auto;
}
.planning-sidebar-horizon {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--color-text-secondary);
  font-size: 11px;
}
.planning-sidebar-horizon input {
  width: 49px;
  height: 27px;
  border: 1px solid var(--color-border-default);
  border-radius: 4px;
  padding: 2px 4px;
  background: var(--color-surface-input);
}
.planning-sidebar-future-day {
  display: grid;
  gap: 6px;
}
.planning-sidebar .planning-sidebar-section .planning-muted {
  margin: 2px 0;
  font-size: 11px;
}
.planning-sidebar .planning-quick-capture {
  margin: 3px 0 0;
}
.planning-sidebar .planning-sidebar-finance-capture form {
  display: grid;
  gap: 7px;
  padding-top: 8px;
}
@media (prefers-reduced-motion: reduce) {
  .planning-sidebar .planning-sidebar-tile {
    transition: none;
  }
}
`;var Sr=`.planning-page {
  font-size: 14px;
  --planning-event-color: #397c9d;
  --planning-task-color: #5a8463;
}
.planning-page .planning-page-tabs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0; padding: 0 8px; }
.planning-page .planning-page-tabs button { min-height: 44px; padding: 8px 4px; font-size: 15px; }
.planning-page .planning-icon-button { width: 44px; height: 44px; min-width: 44px; min-height: 44px; flex-basis: 44px; border-color: transparent; background: transparent; border-radius: 6px; }
.planning-page .planning-icon-button:hover:not(:disabled) { background: var(--color-surface-control-hover); }
.planning-page .planning-standalone-heading { padding: 4px 12px; }
.planning-page .planning-create-actions { gap: 4px; }
.planning-page .planning-month-toolbar { flex-wrap: nowrap; justify-content: space-between; gap: 2px; padding: 2px 6px 2px 12px; min-height: 48px; }
.planning-page .planning-month-picker { position: relative; display: flex; align-items: center; gap: 4px; min-width: 0; min-height: 44px; white-space: nowrap; font-size: 16px; }
.planning-month-picker strong { font-weight: 600; }
.planning-month-picker input { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
.planning-page .planning-date-controls { display: flex; flex-wrap: nowrap; gap: 0; }
.planning-page .planning-today-button { min-width: 38px; padding: 0 3px; font-size: 13px; text-decoration: none; }
.planning-page .planning-calendar-filter-popover { justify-content: space-between; margin: 0 12px 6px; padding: 4px 8px; background: var(--color-surface-panel); border-radius: 6px; }
.planning-page .planning-calendar-layout { display: block; padding: 0 6px 20px; }
.planning-page .planning-calendar-scroll { width: 100%; overflow: visible; }
.planning-page .planning-calendar--month { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); width: 100%; min-width: 0; border: 0; gap: 0; overflow: visible; }
.planning-calendar-weekday { height: 24px; display: flex; justify-content: center; align-items: center; color: var(--color-text-secondary); font-size: 11px; border-bottom: 1px solid var(--color-border-subtle); }
.planning-page .planning-calendar--month .planning-month-cell { display: flex; flex-direction: column; align-items: stretch; justify-content: flex-start; gap: 0; width: 100%; min-width: 0; min-height: 98px; height: 98px; padding: 3px 1px; margin: 0; border: 0; border-bottom: 1px solid var(--color-border-subtle); border-radius: 0; background: transparent; color: var(--color-text-primary); text-align: center; overflow: hidden; }
.planning-page .planning-calendar--month .planning-month-cell:hover { background: var(--color-surface-control-hover); }
.planning-page .planning-calendar--month .planning-month-cell.is-selected { background: var(--color-accent-surface); }
.planning-month-day-number { display: inline-flex; align-self: center; align-items: center; justify-content: center; flex-shrink: 0; width: 25px; height: 25px; border-radius: 50%; font-size: 16px; font-weight: 600; font-variant-numeric: tabular-nums; }
.is-today .planning-month-day-number { color: var(--color-text-on-accent); background: var(--color-accent-fill); }
.is-selected:not(.is-today) .planning-month-day-number { color: var(--color-accent-text); box-shadow: inset 0 0 0 1px var(--color-accent-border); }
.planning-month-lunar { height: 13px; flex-shrink: 0; min-width: 0; max-width: 100%; color: var(--color-text-secondary); font-size: 9px; line-height: 12px; white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
.planning-month-titles { min-height: 0; display: flex; flex-direction: column; gap: 2px; padding-top: 2px; }
.planning-month-title { display: block; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 1px 2px; border-radius: 3px; font-size: 10px; line-height: 13px; text-align: left; color: var(--color-text-primary); }
.planning-month-title--event { background: color-mix(in srgb, var(--planning-event-color) 15%, transparent); }
.planning-month-title--task { background: color-mix(in srgb, var(--planning-task-color) 16%, transparent); }
.planning-month-title.is-ended { opacity: .68; }
.planning-month-more { font-size: 10px; line-height: 12px; text-align: right; color: var(--color-text-secondary); }
.planning-page .planning-month-cell.is-outside { color: var(--color-text-muted); opacity: .55; }
.planning-page .planning-month-cell.is-drop-target { box-shadow: inset 0 0 0 2px var(--color-accent-focus); }
.planning-page .planning-agenda { padding: 0 6px; }
.planning-page .planning-selected-day { margin-top: 14px; }
.planning-page .planning-agenda-day { margin: 0; padding: 0 0 12px; border: 0; border-radius: 0; }
.planning-page .planning-agenda-day > header { display: flex; justify-content: space-between; align-items: center; gap: 8px; min-height: 52px; padding: 6px 0; border-bottom: 1px solid var(--color-border-subtle); background: transparent; }
.planning-page .planning-agenda-date { min-width: 0; }
.planning-page .planning-agenda-date h2 { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; font-size: 15px; overflow-wrap: normal; }
.planning-agenda-date h2 span { color: var(--color-text-secondary); margin: 0; font-size: 13px; font-weight: 400; white-space: nowrap; }
.planning-agenda-date h2 .planning-agenda-date-title { color: var(--color-text-primary); font-size: 15px; font-weight: 600; }
.planning-agenda-date p { margin: 3px 0 0; color: var(--color-text-secondary); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.planning-weather-attribution { margin-left: 6px; color: var(--color-text-muted); font-size: 9px; white-space: nowrap; }
.planning-page .planning-agenda-day > ul { margin: 0; padding: 0; list-style: none; }
.planning-page .planning-agenda-entry { padding: 0; border: 0; border-bottom: 1px solid var(--color-border-subtle); background: transparent; border-radius: 0; }
.planning-page .planning-agenda-row { display: flex; align-items: flex-start; gap: 8px; padding: 10px 0; }
.planning-agenda-time { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; flex: 0 0 72px; padding-top: 2px; color: var(--color-text-secondary); font-size: 11px; line-height: 1.5; overflow-wrap: normal; word-break: keep-all; font-variant-numeric: tabular-nums; }
.planning-agenda-content { flex: 1; min-width: 0; }
.planning-agenda-title-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px; min-width: 0; }
.planning-agenda-title-line > svg { align-self: center; flex-shrink: 0; color: var(--color-text-secondary); }
.planning-agenda-title-line strong { font-size: 15px; font-weight: 550; overflow-wrap: anywhere; }
.planning-ended-label { display: inline-flex; align-items: center; gap: 4px; color: var(--color-text-secondary); font-size: 11px; font-weight: 400; white-space: nowrap; }
.planning-ended-label i { width: 4px; height: 8px; border-radius: 1px; background: var(--color-info-text, #2f608c); }
.planning-page .planning-agenda-notes { margin: 5px 0 0; color: var(--color-text-secondary); line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.planning-page .planning-agenda-row > .planning-icon-button { flex: 0 0 48px; min-width: 48px; width: 48px; height: 48px; margin-top: -8px; }
.planning-page .planning-agenda-day > header { flex-wrap: wrap; }
.planning-agenda-date { flex: 1 1 128px; }
.planning-agenda-day-actions { display: flex; flex: 1 1 auto; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 0; max-width: 100%; }
.planning-page .planning-day-finance { display: flex; flex: 1 1 120px; flex-wrap: wrap; justify-content: flex-end; gap: 4px 12px; min-width: 0; max-width: 100%; padding: 6px 4px; border: 0; background: transparent; text-align: right; }
.planning-day-finance > span { display: flex; flex-direction: column; gap: 3px; }
.planning-day-finance strong { font-size: 13px; font-weight: 600; }
.planning-day-finance small { font-size: 11px; color: var(--color-text-secondary); }
.planning-weather-status, .planning-load-status { color: var(--color-text-secondary); font-size: 12px; }
.planning-page .planning-day-empty { margin: 0; padding: 20px 0; text-align: left; font-size: 13px; }
.planning-page .planning-list-panel { padding: 4px 12px 16px; }
.planning-page .planning-task-row { gap: 4px; padding: 4px 0; min-height: 56px; }
.planning-page .planning-task-content { min-width: 0; padding: 5px 2px; }
.planning-page .planning-task-content strong { font-size: 15px; font-weight: 500; }
.planning-page .planning-task-content > span { font-size: 11px; }
.planning-page .planning-task-row.is-complete { background: #EAF4ED; }
.planning-page .planning-task-row.is-complete.is-selected { box-shadow: inset 0 0 0 1px var(--color-accent-border); }
.planning-page .planning-task-row.is-complete .planning-task-content strong { color: var(--color-text-primary); text-decoration: none; }
.planning-page .planning-task-row.is-complete .planning-task-parent-icon { color: #286A49; }
.planning-page .planning-task-progress { width: 38px; flex-basis: 38px; }
.planning-page .planning-task-children { margin-left: 12px; padding-left: 4px; }
.planning-page .planning-task-expand-space { width: 8px; flex-basis: 8px; }
.planning-page .planning-task-checkbox { width: 19px; height: 19px; margin: 12px 5px 12px 0; }
.planning-page .planning-task-tree .planning-task-tree .planning-task-tree .planning-task-children { margin-left: 4px; }
.planning-page .planning-task-filter { padding: 0 12px; min-height: 32px; font-size: 12px; justify-content: flex-end; }
.planning-page .planning-finance-panel, .planning-page .planning-archive-panel { padding: 4px 12px 20px; }
.planning-finance-topline { display: flex; align-items: center; justify-content: space-between; gap: 4px; min-height: 44px; }
.planning-page .planning-finance-topline .planning-view-segment { border: 0; border-radius: 6px; background: var(--color-surface-panel); }
.planning-page .planning-finance-topline .planning-view-segment button { min-width: 44px; min-height: 40px; border: 0; padding: 5px 9px; background: transparent; }
.planning-page .planning-finance-topline .planning-view-segment button[aria-pressed="true"] { color: var(--color-accent-text); background: var(--color-surface-selected); font-weight: 600; }
.planning-finance-quick-actions { display: flex; align-items: center; gap: 0; }
.planning-filter-trigger { display: inline-flex; align-items: center; justify-content: center; gap: 4px; min-height: 48px; padding: 4px 6px; border: 0; border-radius: 4px; background: transparent; font-size: 12px; }
.planning-filter-trigger.is-filtered { color: var(--color-accent-text); background: var(--color-accent-surface); }
.planning-category-add { display: inline-flex; align-items: center; justify-content: center; gap: 2px; min-height: 44px; padding: 4px; border: 0; border-radius: 6px; background: transparent; }
.planning-category-add:hover { background: var(--color-surface-control-hover); }
.planning-page .planning-icon-button.is-filtered { color: var(--color-accent-text); background: var(--color-accent-surface); }
.planning-finance-filter-panel { padding: 8px 0 10px; margin-bottom: 8px; border-bottom: 1px solid var(--color-border-subtle); }
.planning-page .planning-finance-filters .planning-filter-bar { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; padding: 0 0 8px; }
.planning-page .planning-finance-filters label { display: flex; flex-direction: column; align-items: stretch; gap: 4px; min-width: 0; margin: 0; font-size: 12px; }
.planning-page .planning-finance-filters :is(input, select) { width: 100%; min-width: 0; max-width: 100%; min-height: 44px; padding: 7px 8px; border: 1px solid var(--color-border-default); border-radius: 4px; background: var(--color-surface-input); font-size: 14px; }
.planning-filter-submit { justify-content: flex-end; padding-top: 4px; }
.planning-filter-submit > .planning-text-button { margin-right: auto; }
.planning-finance-more-options { margin-top: 8px; border-top: 1px solid var(--color-border-subtle); }
.planning-finance-more-options summary { display: flex; align-items: center; min-height: 44px; color: var(--color-text-secondary); cursor: pointer; font-size: 13px; }
.planning-finance-more-options summary::after { content: "+"; margin-left: auto; font-size: 18px; }
.planning-finance-more-options[open] summary::after { content: "\u2212"; }
.planning-finance-preferences { display: flex; align-items: flex-end; gap: 8px; flex-wrap: wrap; padding-bottom: 8px; }
.planning-finance-preferences > label { flex: 1; min-width: 120px; }
.planning-page .planning-finance-range-label { margin: 5px 0; font-size: 11px; color: var(--color-text-secondary); }
.planning-page .planning-finance-totals { display: flex; flex-direction: column; gap: 4px; margin: 0; padding: 8px 0; border: 0; border-bottom: 1px solid var(--color-border-subtle); border-radius: 0; background: transparent; }
.planning-page .planning-currency-summary { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px 10px; padding: 0; border: 0; border-radius: 0; background: transparent; font-size: 11px; }
.planning-currency-summary > strong { font-size: 11px; color: var(--color-text-secondary); }
.planning-currency-summary > span b { display: inline; margin-left: 2px; font-size: 13px; font-weight: 500; color: var(--color-text-primary); }
.planning-finance-content { display: flex; flex-direction: column; gap: 14px; }
.planning-page .planning-semantic-charts { min-width: 0; padding: 8px 0 12px; border: 0; border-bottom: 1px solid var(--color-border-subtle); }
.planning-chart-meaning-tabs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.planning-chart-meaning-tabs button { padding: 5px 2px; min-height: 44px; border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: var(--color-text-secondary); font-size: 13px; }
.planning-chart-meaning-tabs button[aria-pressed="true"] { color: var(--color-accent-text); border-bottom-color: var(--color-accent-text); font-weight: 600; }
.planning-chart-options { display: grid; grid-template-columns: 52px minmax(0, 1fr) 76px; gap: 6px; margin: 8px 0 0; }
.planning-chart-time-controls > .planning-chart-options { flex: 1 1 100%; width: 100%; }
.planning-chart-year-picker { display: flex; gap: 6px; min-width: 0; }
.planning-chart-year-picker select { flex: 1; width: 0; min-width: 0; }
@media (max-width: 420px) {
  .planning-chart-options--year { grid-template-columns: 1fr 1fr; }
  .planning-chart-options--year > .planning-chart-year-picker { grid-column: 1 / -1; grid-row: 2; }
}
.planning-chart-options :is(input, select) { min-width: 0; width: 100%; min-height: 40px; border: 1px solid var(--color-border-subtle); border-radius: 4px; padding: 5px 6px; background: var(--color-surface-input); font-size: 13px; }
.planning-chart-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 44px; margin: 3px 0 0; }
.planning-chart-title h3 { margin: 0; font-size: 14px; font-weight: 550; overflow-wrap: anywhere; }
.planning-chart-direction { display: flex; align-items: center; gap: 0; }
.planning-page .planning-chart-direction .planning-icon-button { width: 32px; min-width: 32px; flex-basis: 32px; }
.planning-page .planning-chart-direction .planning-view-segment { border: 0; border-radius: 4px; }
.planning-page .planning-chart-direction .planning-view-segment button { min-height: 32px; min-width: 38px; border: 0; padding: 3px 5px; font-size: 12px; }
.planning-chart-category-options { display: flex; align-items: flex-end; gap: 8px; padding-top: 8px; }
.planning-chart-category-options > label { display: grid; flex: 1; min-width: 0; gap: 4px; font-size: 12px; color: var(--color-text-secondary); }
.planning-chart-category-options select { width: 100%; min-width: 0; min-height: 48px; padding: 5px 8px; border: 1px solid var(--color-border-default); border-radius: 4px; background: var(--color-surface-input); }
.planning-page .planning-chart-category-options .planning-view-segment button { min-height: 40px; }
.planning-page .planning-chart-canvas { width: 100%; height: 210px; padding: 6px 0; }
.planning-chart-empty { min-height: 170px; display: flex; align-items: center; justify-content: center; margin: 0; color: var(--color-text-secondary); font-size: 13px; }
.planning-page .planning-chart-legend { display: grid; grid-template-columns: minmax(0, 1fr); gap: 5px 12px; max-height: 156px; overflow: auto; margin: 6px 0 0; padding: 0; list-style: none; }
.planning-page .planning-chart-legend li { display: grid; grid-template-columns: 7px minmax(0, 1fr) minmax(0, max-content); align-items: center; min-width: 0; gap: 5px; font-size: 12px; }
.planning-chart-legend li > span:first-child { flex-shrink: 0; width: 7px; height: 7px; border-radius: 3px; }
.planning-chart-legend li > span:nth-child(2) { min-width: 0; overflow-wrap: anywhere; }
.planning-chart-legend b { font-weight: 500; }
.planning-page .planning-chart-legend b { white-space: nowrap; overflow-wrap: normal; overflow-x: auto; max-width: 100%; }
.planning-chart-scope { margin: 0 0 4px; font-size: 12px; line-height: 1.5; color: var(--color-text-secondary); }
.planning-chart-values { margin-top: 8px; font-size: 12px; }
.planning-chart-values summary { display: flex; align-items: center; min-height: 48px; color: var(--color-text-secondary); cursor: pointer; }
.planning-chart-values dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 6px 16px; margin: 0; }
.planning-chart-values dl > div { display: flex; justify-content: space-between; gap: 8px; }
.planning-chart-values dd { margin: 0; font-variant-numeric: tabular-nums; }
.planning-page .planning-analysis-actions { margin: 10px 0 0; padding: 0; border: 0; }
.planning-analysis-actions > button { width: 100%; min-height: 40px; font-size: 13px; background: transparent; }
.planning-analysis-actions p { margin: 6px 0 0; font-size: 12px; }
.planning-page .planning-finance-rows > .planning-section-header { min-height: 36px; }
.planning-finance-rows h3 { font-size: 14px; font-weight: 600; margin: 0; }
.planning-page .planning-record { min-width: 0; gap: 10px; padding: 10px 8px; border-radius: 6px; flex-wrap: wrap; }
.planning-page .planning-record-main { flex: 1 1 116px; }
.planning-record-list > li + li { margin-top: 4px; }
.planning-page .planning-record-main { min-width: 0; gap: 5px; }
.planning-record-main > strong { font-size: 15px; font-weight: 500; line-height: 1.4; overflow-wrap: anywhere; }
.planning-record-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.planning-record-meta time { font-size: 11px; }
.planning-category-badge { display: inline-flex; align-items: center; align-self: flex-start; width: fit-content; max-width: 100%; min-width: 0; gap: 4px; padding: 2px 6px; border: 0; border-radius: 6px; color: var(--color-text-primary) !important; font-size: 11px; line-height: 1.5; overflow-wrap: anywhere; }
.planning-category-badge i { display: inline-block; flex-shrink: 0; width: 5px; height: 5px; border-radius: 50%; }
.planning-page .planning-money { flex: 0 0 auto; max-width: 100%; margin-left: auto; font-size: 13px; text-align: right; overflow-wrap: normal; overflow-x: auto; }
.planning-page :is(.planning-money strong, .planning-money small, .planning-chart-values dd, .planning-day-finance strong, .planning-day-finance small) { white-space: nowrap; overflow-wrap: normal; word-break: normal; }
.planning-page .planning-money > strong { font-weight: 550; }
.planning-page .planning-money small { font-size: 10px; }
.planning-page .planning-finance-pagination { justify-content: center; padding: 8px 0; font-size: 12px; }
.planning-options-dialog { max-width: 460px; padding: 12px; }
.planning-options-dialog .planning-fields { padding: 10px 0; border: 0; }
.planning-options-dialog .planning-category-color-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.planning-color-swatch { display: flex; align-items: center; gap: 6px; padding: 5px 8px; border-radius: 6px; color: var(--color-text-primary) !important; }
.planning-color-swatch i { display: inline-block; width: 14px; height: 14px; border-radius: 4px; }
.planning-category-color-row > input[type="color"] { width: 44px; min-width: 44px; padding: 4px; }
.planning-category-manager-list { max-height: 34dvh; overflow: auto; padding: 0; margin: 8px 0 0; list-style: none; }
.planning-category-manager-list button { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; min-height: 44px; padding: 8px 0; border: 0; border-bottom: 1px solid var(--color-border-subtle); background: transparent; text-align: left; }
.planning-category-manager-list button > .planning-muted { font-size: 11px; }
.planning-delete-button { color: var(--color-text-danger); }
.planning-occurrence-history { margin-top: 18px; border-top: 1px solid var(--color-border-subtle); }
.planning-occurrence-history > h3 { font-size: 14px; }
.planning-page .planning-archive-row-main { gap: 4px; min-height: 56px; }
.planning-page .planning-occurrence-history .planning-filter-bar { padding: 4px 0 8px; gap: 8px; }
.planning-page .planning-occurrence-history .planning-filter-bar > label { display: grid; flex: 1; min-width: 0; font-size: 12px; }
.planning-page .planning-occurrence-history input { width: 100%; min-width: 0; padding: 5px; border: 1px solid var(--color-border-default); border-radius: 4px; background: var(--color-surface-input); }
@media (min-width: 720px) {
  .planning-page .planning-calendar-layout { padding-inline: 16px; }
  .planning-page .planning-calendar--month .planning-month-cell { min-height: 132px; height: 132px; padding: 4px; }
  .planning-month-title { font-size: 12px; line-height: 17px; }
  .planning-month-lunar { font-size: 10px; }
  .planning-finance-content.is-records { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: start; gap: 24px; }
  .planning-page .planning-chart-canvas { height: 260px; }
  .planning-page .planning-finance-panel { padding-inline: 20px; }
}
@media (prefers-reduced-motion: no-preference) {
  .planning-month-day-number, .planning-page-tabs button { transition: color 120ms ease-out, background-color 120ms ease-out; }
}
`;function oa(){(0,Tr.useInsertionEffect)(()=>Rr("yichen.planning.v2",`${Cr}
${Nr}
${Sr}`),[])}var kd=Object.freeze({view:"month",showCompleted:!1,showUnscheduled:!1});function Dr(n,e){try{localStorage.setItem(`yichen.planning.view:${n}`,JSON.stringify(e))}catch{}}var Ir=new WeakMap,ml=0;function sa(n){let e=Ir.get(n);return e===void 0&&(e=++ml,Ir.set(n,e)),e}var U=E(J());function ca(n,e="records"){return n==="tasks"?"task":n==="finance"?e==="budgets"?"budget":"record":"event"}function zr(n,e,t,r){if(n===void 0)return!1;if(e!==null)return"itemId"in n&&"itemId"in e?n.itemId===e.itemId:"kind"in n&&"kind"in e?n.kind===e.kind&&(n.date??r)===e.date&&n.parentTaskId===e.parentTaskId:!1;if(t===null)return!1;if("occurrence"in n&&t.type==="occurrence")return n.occurrence.series_id===t.occurrence.series_id&&n.occurrence.occurrence_id===t.occurrence.occurrence_id;if("finance"in n&&t.type==="finance"){let a=n.finance,l=t.target;return a.kind!==l.kind?!1:a.entityId!==void 0||l.entityId!==void 0?a.entityId===l.entityId:a.date===l.date&&a.amount===l.amount&&a.currency===l.currency&&a.direction===l.direction&&a.title===l.title&&a.category===l.category}return!1}function Ga(n){return oa(),(0,U.jsx)(fl,{...n},sa(n.runtime))}function fl({runtime:n,timeZone:e=At(),initialDate:t,initialView:r,initialTarget:a,onSendAnalysis:l,hostHeader:s=!1,onHeaderChange:o,onCreateReady:i,onPickColor:p,weather:d,onCalendarOpen:g,onWeatherRange:b,onRefreshWeather:m}){let v=(0,bn.useMemo)(()=>Kn(e),[e])(Date.now()).date,[c,y]=(0,bn.useState)(a!==void 0&&"date"in a&&a.date!==void 0?a.date:t??v),f="month",[_,j]=(0,bn.useState)(a!==void 0&&"view"in a?a.view==="settings"?"finance":a.view??"calendar":a!==void 0&&"kind"in a&&a.kind==="task"?"tasks":"calendar"),[u,R]=(0,bn.useState)("all"),[S,M]=(0,bn.useState)(!1),[D,A]=(0,bn.useState)(null),[V,C]=(0,bn.useState)(!1),z=(0,bn.useRef)(!1),h=(0,bn.useRef)(!0);(0,bn.useEffect)(()=>(h.current=!0,()=>{h.current=!1}),[]),(0,bn.useEffect)(()=>Dr(n.preferenceScope,{view:f,showCompleted:!0,showUnscheduled:!1}),[n.preferenceScope,f]);let[I,B]=(0,bn.useState)(()=>ca(_,a!==void 0&&"financeSection"in a?a.financeSection:"records")),[G,O]=(0,bn.useState)(()=>a!==void 0&&"finance"in a?{type:"finance",target:a.finance}:a!==void 0&&"occurrence"in a?{type:"occurrence",occurrence:a.occurrence}:null),[Y,$]=(0,bn.useState)(a!==void 0&&"financeSection"in a?a.financeSection??"records":"records"),[un,k]=(0,bn.useState)(null);(0,bn.useEffect)(()=>{B(ca(_,Y))},[_,Y]);let[dn,an]=(0,bn.useState)(100),[en,P]=(0,bn.useState)(()=>a!==void 0&&"itemId"in a?{itemId:a.itemId}:a!==void 0&&"kind"in a?{kind:a.kind,date:a.date??t??v,...a.parentTaskId===void 0?{}:{parentTaskId:a.parentTaskId}}:null);Li(en!==null||G!==null);let[Z,yn]=(0,bn.useState)(null),kn=(0,bn.useRef)(Z),Fn=(0,bn.useCallback)(x=>{kn.current=x,yn(x)},[]),$n=(0,bn.useRef)(a),w=(0,bn.useMemo)(()=>ut(c,f),[c,f]),Nn=(0,bn.useRef)({onCalendarOpen:g,onWeatherRange:b});Nn.current={onCalendarOpen:g,onWeatherRange:b};let Dn=(0,bn.useRef)(!1),te=(0,bn.useRef)("");(0,bn.useEffect)(()=>{if(_!=="calendar"){Dn.current=!1,te.current="";return}if(!Dn.current&&(en!==null||G!==null))return;let x={from:w.startDate,through:ln(w.endDate,-1)},Rn=`${x.from}:${x.through}`;Dn.current?te.current!==Rn&&Nn.current.onWeatherRange?.(x):(Dn.current=!0,Nn.current.onCalendarOpen?.(x)),te.current=Rn},[_,w.startDate,w.endDate,en,G]);let Ne={kinds:_==="plans"?["event"]:u==="all"?[]:[u],task_statuses:["todo","in_progress"],archive:"all",parent_task_id:null,roots_only:!1,undated_only:!1},Se=JSON.stringify({range:w,timeZone:e,filters:Ne}),Gn=Je(n,Se,x=>n.calendarList({range:{start_date:w.startDate,end_date:w.endDate,time_zone:e},page:{cursor:x,limit:100},filters:Ne}),_==="calendar"||_==="plans"),Qe={start_date:w.startDate,end_date:w.endDate,time_zone:e},En=mn(n,`recurrences:${JSON.stringify(Qe)}:${dn}`,()=>n.recurrenceList({archive:"all",range:Qe,limit:dn,item_id:null}),_==="calendar"||_==="plans"),Te=mn(n,`calendar:finance:${JSON.stringify(Qe)}`,()=>n.financeStatistics({...bt,range:Qe}),_==="calendar"),X=(0,bn.useMemo)(()=>lt(Gn.data?.items??[],En.data?.series??[],En.data?.occurrences??[],!1,_==="plans"?"event":u,!0),[Gn.data?.items,u,En.data?.occurrences,En.data?.series,_]),de=(0,bn.useMemo)(()=>new Map(En.data?.occurrences.map(x=>[Ke(x),x])??[]),[En.data?.occurrences]),Vn=(0,bn.useMemo)(()=>new Map(Te.data?.days.map(x=>[x.date,x])??[]),[Te.data?.days]),pa={kinds:["task"],task_statuses:[],archive:"active",parent_task_id:null,roots_only:!0,undated_only:!1},pt=(0,bn.useCallback)((x,Rn=c)=>{x==="record"||x==="budget"?(P(null),O({type:"finance",target:{kind:x,date:Rn}})):(O(null),x==="task"&&j("tasks"),P({kind:x,date:Rn}))},[c]),qe=x=>{let Rn=de.get(x),Zn=Rn===void 0?{itemId:x}:{occurrence:Rn};if(en!==null||G!==null){zr(Zn,en,G,c)||Fn({target:Zn});return}Rn!==void 0?(P(null),O({type:"occurrence",occurrence:Rn})):(O(null),P({itemId:x}))},ga=(0,bn.useCallback)(x=>{y(x)},[]),ve=(0,bn.useCallback)(x=>{if(Fn(null),O(null),x!==void 0&&"occurrence"in x){P(null),O({type:"occurrence",occurrence:x.occurrence});return}if(x!==void 0&&"finance"in x){P(null),O({type:"finance",target:x.finance});return}if(x!==void 0&&"itemId"in x){x.view!==void 0&&j(x.view),P({itemId:x.itemId});return}if(x!==void 0&&"kind"in x){x.parentTaskId!==void 0?(j("tasks"),P({kind:"task",date:x.date??c,parentTaskId:x.parentTaskId})):pt(x.kind,x.date??c);return}if(P(null),x!==void 0&&"view"in x){j(x.view==="settings"?"finance":x.view??"calendar"),B(ca(x.view??"calendar",x.view==="finance"&&"financeSection"in x?x.financeSection??"records":"records")),x.view==="finance"&&($("financeSection"in x?x.financeSection??"records":"records"),k(null));return}j("calendar"),x!==void 0&&"date"in x&&ga(x.date)},[c,pt,Fn,ga]),ua=x=>{en!==null||G!==null?Fn({target:x}):ve(x)},Dt=(x,Rn=c)=>{en!==null||G!==null?Fn({target:x==="record"||x==="budget"?{finance:{kind:x,date:Rn}}:{kind:x,date:Rn}}):pt(x,Rn)},Ze=s?ca(_,Y):I;(0,bn.useEffect)(()=>(o?.({view:_,newKind:Ze,title:Ze==="task"?"\u65B0\u5EFA\u4EFB\u52A1":Ze==="record"?"\u8BB0\u4E00\u7B14":Ze==="budget"?"\u65B0\u5EFA\u9884\u7B97":"\u65B0\u5EFA\u65E5\u7A0B"}),i?.(()=>Dt(Ze)),()=>i?.(null)),[c,G,en,Ze,i,o,_]),(0,bn.useEffect)(()=>{$n.current!==a&&($n.current=a,!zr(a,en,G,c)&&(en!==null||G!==null?Fn({target:a}):ve(a)))},[c,ve,G,en,a,Fn]);let Ha=()=>{let x=kn.current;x!==null?ve(x.target):P(null)},gt=()=>{let x=kn.current;x!==null?ve(x.target):O(null)},jr=async x=>{if(!z.current){z.current=!0,C(!0),A(null);try{let Rn=de.get(x.itemId);if(Rn!==void 0){let ma=(await n.get({item_id:Rn.item_id})).item,Br=await za(n,{...ma,schedule:Rn.schedule},x.fromDate,x.toDate,e),fa=Cn(),Gr={mutation_id:fa,series_id:Rn.series_id,occurrence_id:Rn.occurrence_id,expected_revision:Rn.revision,original_schedule:{...Rn.original_schedule},action:"reschedule",schedule:Br};await Pt(n,{mutationId:fa,operation:"planning.occurrence.change",label:"\u6539\u671F\u672C\u6B21\u53D1\u751F",send:()=>n.occurrenceChange(Gr),lookup:()=>n.scheduleOperationGet({mutation_id:fa})});return}let Zn=(await n.get({item_id:x.itemId})).item;if(Zn.revision!==x.revision)throw In("planning.revision_conflict");let It=Cn(),Va=he(Zn);if(Zn.kind==="task")await _e(n,It,"task_update",()=>n.taskUpdate({mutation_id:It,precondition:Va,title:Zn.title,body:Zn.body,notes:Zn.notes,parent_task_id:Zn.parent_task_id,task_date:x.toDate}));else if(Zn.kind==="event"){let ma=await za(n,Zn,x.fromDate,x.toDate,e);await _e(n,It,"event_update",()=>n.eventUpdate({mutation_id:It,precondition:Va,title:Zn.title,notes:Zn.notes,schedule:ma}))}}catch(Rn){h.current&&A(Rn)}finally{z.current=!1,h.current&&C(!1)}}};return(0,U.jsxs)("div",{className:"planning-page",children:[(0,U.jsxs)("div",{className:"planning-page-main",children:[s?null:(0,U.jsxs)("header",{className:"planning-page-heading planning-standalone-heading",children:[(0,U.jsx)("h1",{children:"\u8BA1\u5212"}),(0,U.jsxs)("div",{className:"planning-create-actions",children:[(0,U.jsxs)("select",{"aria-label":"\u65B0\u5EFA\u7C7B\u578B",value:I,onChange:x=>B(x.currentTarget.value),children:[(0,U.jsx)("option",{value:"task",children:"\u4EFB\u52A1"}),(0,U.jsx)("option",{value:"event",children:"\u65E5\u7A0B"}),(0,U.jsx)("option",{value:"record",children:"\u6536\u652F"}),(0,U.jsx)("option",{value:"budget",children:"\u9884\u7B97"})]}),(0,U.jsxs)("button",{type:"button",className:"planning-button planning-button--primary",onClick:()=>Dt(I),children:[(0,U.jsx)(Sn,{size:16,"aria-hidden":"true"}),"\u65B0\u5EFA"]}),(0,U.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5F52\u6863","aria-label":"\u5F52\u6863",onClick:()=>ua({view:"archive"}),children:(0,U.jsx)(De,{size:18})})]})]}),(0,U.jsx)("nav",{className:"planning-page-tabs","aria-label":"\u8BA1\u5212\u89C6\u56FE",children:[["calendar","\u65E5\u5386"],["tasks","\u4EFB\u52A1"],["plans","\u8BA1\u5212"],["finance","\u6536\u652F"]].map(([x,Rn])=>(0,U.jsx)("button",{type:"button","aria-current":_===x?"page":void 0,onClick:()=>ua({view:x}),children:Rn},x))}),(0,U.jsx)(Jt,{runtime:n}),(0,U.jsx)(Ut,{runtime:n}),_==="calendar"||_==="plans"?(0,U.jsxs)(U.Fragment,{children:[(0,U.jsxs)("div",{className:"planning-calendar-toolbar planning-month-toolbar",children:[(0,U.jsxs)("label",{className:"planning-month-picker",children:[(0,U.jsx)("strong",{children:gi(c,"month")}),(0,U.jsx)(nt,{size:14,"aria-hidden":"true"}),(0,U.jsx)("input",{type:"month","aria-label":"\u8DF3\u8F6C\u6708\u4EFD",value:c.slice(0,7),onChange:x=>{x.currentTarget.value&&y(`${x.currentTarget.value}-01`)}})]}),(0,U.jsxs)("div",{className:"planning-date-controls",children:[(0,U.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u4E0A\u4E2A\u6708","aria-label":"\u4E0A\u4E2A\u6708",onClick:()=>y(x=>mt(x,f,-1)),children:(0,U.jsx)(ke,{size:17,"aria-hidden":"true"})}),(0,U.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u4E0B\u4E2A\u6708","aria-label":"\u4E0B\u4E2A\u6708",onClick:()=>y(x=>mt(x,f,1)),children:(0,U.jsx)(ae,{size:17,"aria-hidden":"true"})}),(0,U.jsx)("button",{type:"button",className:"planning-text-button planning-today-button",onClick:()=>y(v),children:"\u4ECA\u5929"}),_==="calendar"?(0,U.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u65E5\u5386\u7B5B\u9009","aria-label":"\u65E5\u5386\u7B5B\u9009","aria-expanded":S,onClick:()=>M(x=>!x),children:(0,U.jsx)(et,{size:17})}):null]})]}),_==="calendar"&&S?(0,U.jsxs)("div",{className:"planning-filter-bar planning-calendar-filter-popover",children:[(0,U.jsxs)("select",{"aria-label":"\u8BB0\u5F55\u7C7B\u578B",value:u,onChange:x=>R(x.currentTarget.value),children:[(0,U.jsx)("option",{value:"all",children:"\u65E5\u7A0B\u4E0E\u4EFB\u52A1"}),(0,U.jsx)("option",{value:"event",children:"\u65E5\u7A0B"}),(0,U.jsx)("option",{value:"task",children:"\u4EFB\u52A1"})]}),(0,U.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>M(!1),children:"\u6536\u8D77"})]}):null,Gn.error!==null?(0,U.jsx)("p",{className:"planning-error planning-page-error",role:"alert",children:tn(Gn.error)}):null,D!==null?(0,U.jsx)("p",{className:"planning-error planning-page-error",role:"alert",children:tn(D)}):null,En.error!==null||Te.error!==null?(0,U.jsx)("p",{className:"planning-error planning-page-error",role:"alert",children:tn(En.error??Te.error)}):null,(0,U.jsx)("div",{className:"planning-calendar-layout",children:(0,U.jsxs)("div",{className:"planning-calendar-scroll","aria-busy":Gn.pending,children:[_==="plans"?(0,U.jsx)(Fa,{runtime:n,range:w,timeZone:e,today:v,weather:d,items:X,financialDates:new Set,contentResolved:Gn.data!==null&&En.data!==null&&!Gn.pending&&!En.pending&&Gn.error===null&&En.error===null&&Gn.data.next_cursor===null&&!En.data.has_more,onSelect:qe,onCreate:x=>pt("event",x),resolveItemId:x=>de.get(x)?.item_id??x,dayFooter:()=>null}):(0,U.jsxs)(U.Fragment,{children:[(0,U.jsx)(qi,{range:w,view:f,anchor:c,today:v,timeZone:e,items:X,selectedDate:c,onSelectDate:ga,onSelectItem:qe,onCreate:x=>pt("event",x),onReschedule:V?void 0:x=>{jr(x)},occurrenceStates:new Map(Array.from(de,([x,Rn])=>[x,Rn.status]))}),(0,U.jsx)(Fa,{runtime:n,range:{startDate:c,endDate:ln(c,1),dates:[c]},timeZone:e,today:v,weather:d,items:X,onSelect:qe,onCreate:x=>Dt("event",x),resolveItemId:x=>de.get(x)?.item_id??x,financialDates:new Set,contentResolved:!Gn.pending&&!En.pending,showEmptyDays:!0,onRefreshWeather:m===void 0?void 0:()=>m({from:w.startDate,through:ln(w.endDate,-1)}),dayFooter:x=>(0,U.jsx)(Gi,{summary:Vn.get(x),onOpen:()=>{k(x),$("records"),j("finance")}})})]}),Gn.data===null&&Gn.pending?(0,U.jsx)("p",{className:"planning-loading",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u65E5\u5386"}):null,Gn.data?.next_cursor!=null?(0,U.jsx)("button",{type:"button",className:"planning-button planning-load-more",disabled:Gn.pending,onClick:Gn.loadMore,children:"\u663E\u793A\u66F4\u591A"}):null,En.data?.has_more?dn<1e3?(0,U.jsx)("button",{type:"button",className:"planning-button planning-load-more",disabled:En.pending,onClick:()=>an(x=>Math.min(x+100,1e3)),children:"\u66F4\u591A\u91CD\u590D\u5B89\u6392"}):(0,U.jsx)("p",{className:"planning-notice",children:"\u5F53\u524D\u8303\u56F4\u91CD\u590D\u8BB0\u5F55\u8F83\u591A\uFF0C\u8BF7\u7F29\u5C0F\u65E5\u671F\u8303\u56F4"}):null]})})]}):_==="tasks"?(0,U.jsx)(U.Fragment,{children:(0,U.jsx)(Pr,{runtime:n,title:"\u4EFB\u52A1",filters:pa,onSelect:qe,...s?{}:{onCreate:()=>Dt("task")},onCreateChild:x=>ua({kind:"task",date:c,parentTaskId:x}),...en!==null&&"itemId"in en?{selectedId:en.itemId}:{}})}):_==="finance"?(0,U.jsx)(xr,{runtime:n,today:v,...un===null?{}:{initialDateRange:{startDate:un,endDate:un}},timeZone:e,initialSection:Y,onEdit:x=>O({type:"finance",target:x}),onSectionChange:$,onCategories:()=>O({type:"category"}),...l===void 0?{}:{onSendAnalysis:l}},un??"natural-month"):(0,U.jsx)(wr,{runtime:n,today:v,timeZone:e,onSelect:qe})]}),en!==null?(0,U.jsx)("div",{className:"planning-editor-layer",children:(0,U.jsx)(ar,{runtime:n,target:en,date:c,timeZone:e,onClose:Ha,onSaved:Ha,onSelectItem:qe,onCreateChild:x=>P({kind:"task",date:c,parentTaskId:x.item_id}),navigationRequested:Z!==null,onNavigationConfirmed:()=>{Z!==null&&ve(Z.target)},onNavigationCancelled:()=>Fn(null)},"itemId"in en?en.itemId:`${en.kind}:${en.date}:${en.parentTaskId??"root"}`)}):null,G?.type==="category"?(0,U.jsx)(br,{runtime:n,onClose:gt,onPickColor:p,navigationRequested:Z!==null,onNavigationConfirmed:()=>{Z!==null&&ve(Z.target)},onNavigationCancelled:()=>Fn(null)}):G?.type==="finance"?(0,U.jsx)(rr,{runtime:n,target:G.target,date:c,timeZone:e,onClose:gt,onSaved:gt,navigationRequested:Z!==null,onNavigationConfirmed:()=>{Z!==null&&ve(Z.target)},onNavigationCancelled:()=>Fn(null)},`${G.target.kind}:${G.target.entityId??JSON.stringify(G.target)}`):G?.type==="occurrence"?(0,U.jsx)(kr,{runtime:n,occurrence:G.occurrence,date:c,timeZone:e,onClose:gt,onSaved:gt,onSelectSeries:qe,navigationRequested:Z!==null,onNavigationConfirmed:()=>{Z!==null&&ve(Z.target)},onNavigationCancelled:()=>Fn(null)},G.occurrence.occurrence_id):null]})}var Le=E(_n());function Fr(n){return Number.isInteger(n)&&n>=1&&n<=90?n:5}function Er(n){try{return Fr(Number(localStorage.getItem(`yichen.planning.sidebar-days:${n}`)??5))}catch{return 5}}function Mr(n,e){try{localStorage.setItem(`yichen.planning.sidebar-days:${n}`,String(Fr(e)))}catch{}}var $e=E(_n());function bl(n,e){let t=Kn(e),r=t(n).date,a=n,l=n+2880*60*1e3;for(;l-a>1;){let s=Math.floor((a+l)/2);t(s).date===r?a=s:l=s}return l}function Ar(n){let e=(0,$e.useMemo)(()=>Kn(n),[n]),[t,r]=(0,$e.useState)(()=>e(Date.now()).date),a=(0,$e.useCallback)(()=>r(e(Date.now()).date),[e]);return(0,$e.useEffect)(()=>{let l,s=()=>{clearTimeout(l),a();let i=Date.now();l=setTimeout(s,bl(i,n)-i+1)};s();let o=()=>{document.visibilityState==="visible"&&s()};return document.addEventListener("visibilitychange",o),()=>{clearTimeout(l),document.removeEventListener("visibilitychange",o)}},[a,n]),{today:t,refresh:a}}var K=E(J());function Or({runtime:n,timeZone:e,onOpen:t,children:r,pendingOperations:a}){let{today:l,refresh:s}=Ar(e),[o,i]=(0,Le.useState)(()=>Er(n.preferenceScope)),[p,d]=(0,Le.useState)(String(o)),[g,b]=(0,Le.useState)(0),m=(0,Le.useMemo)(()=>Array.from({length:o+1},(C,z)=>ln(l,z)),[l,o]),N={start_date:l,end_date:ln(l,o+1),time_zone:e},v=JSON.stringify({range:N,refreshIndex:g}),c=mn(n,`sidebar:calendar:${v}`,()=>n.calendarList({range:N,page:{cursor:null,limit:100},filters:{kinds:[],task_statuses:[],archive:"active",parent_task_id:null,roots_only:!1,undated_only:!1}})),y=mn(n,`sidebar:recurrence:${v}`,()=>n.recurrenceList({range:N,limit:100,item_id:null,archive:"active"})),f=mn(n,`sidebar:tasks:${g}`,()=>n.itemsList({page:{cursor:null,limit:8},filters:{kinds:["task"],task_statuses:[],archive:"active",parent_task_id:null,roots_only:!0,undated_only:!1}})),_=mn(n,`sidebar:records:${v}`,()=>n.financeRecordsList({range:N,archive:"active",direction:null,effective_currency:null,category:null,search:null,min_amount:null,max_amount:null,page:{cursor:null,limit:50}})),j=(0,Le.useMemo)(()=>new Map((y.data?.occurrences??[]).map(C=>[Ke(C),C])),[y.data]),u=(0,Le.useMemo)(()=>Me(lt(c.data?.items??[],y.data?.series??[],y.data?.occurrences??[],!1,"all"),m,e),[c.data,y.data,m,e]),R=new Map((f.data?.task_progress??[]).map(C=>[C.task_id,C])),S=c.pending||y.pending||_.pending,M=c.error??y.error??_.error,D=c.data?.next_cursor!=null||y.data?.has_more===!0||_.data?.next_cursor!=null,A=m.slice(1).filter(C=>(u.get(C)?.length??0)>0||_.data?.records.some(z=>z.date===C)),V=(C,z)=>{let h=u.get(C)??[],I=_.data?.records.filter(B=>B.date===C)??[];return(0,K.jsxs)(K.Fragment,{children:[(0,K.jsxs)("div",{className:"planning-sidebar-tiles",children:[h.slice(0,z).map(({item:B,timeLabel:G})=>{let O=j.get(B.item_id);return(0,K.jsxs)("button",{type:"button",className:`planning-sidebar-tile is-${B.kind}`,onClick:()=>t(O!==void 0?{occurrence:O}:B.kind==="task"?{itemId:B.item_id,view:"tasks"}:{itemId:B.item_id}),children:[(0,K.jsxs)("span",{className:"planning-sidebar-tile-heading",children:[(0,K.jsx)("small",{children:G}),(0,K.jsx)("small",{children:B.kind==="task"?"\u4EFB\u52A1":"\u65E5\u7A0B"})]}),(0,K.jsx)("strong",{className:"planning-sidebar-item-title",children:B.title}),B.notes_preview?(0,K.jsx)("span",{className:"planning-sidebar-note",children:B.notes_preview}):null]},B.item_id)}),I.slice(0,Math.max(0,z-h.length)).map(B=>(0,K.jsxs)("button",{type:"button",className:"planning-sidebar-tile is-finance",onClick:()=>t({finance:{kind:"record",entityId:B.record_id}}),children:[(0,K.jsxs)("span",{className:"planning-sidebar-tile-heading",children:[(0,K.jsx)("small",{children:B.category??"\u6536\u652F"}),(0,K.jsx)("small",{children:B.direction==="income"?"\u6536\u5165":"\u652F\u51FA"})]}),(0,K.jsx)("strong",{className:"planning-sidebar-item-title",children:B.title||(B.direction==="income"?"\u6536\u5165":"\u652F\u51FA")}),(0,K.jsxs)("span",{className:"planning-sidebar-note",children:[B.money.currency," ",B.money.amount]})]},B.record_id))]}),!S&&M===null&&!D&&h.length+I.length===0?(0,K.jsx)("p",{className:"planning-muted",children:"\u6682\u65E0\u5B89\u6392"}):null,h.length+I.length>z||D?(0,K.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>t({date:C}),children:"\u67E5\u770B\u5F53\u65E5\u5168\u90E8"}):null]})};return(0,K.jsxs)("section",{className:"sidebar-surface planning-sidebar","aria-label":"\u8BA1\u5212",children:[(0,K.jsxs)("header",{className:"planning-section-header",children:[(0,K.jsx)("h2",{children:"\u8BA1\u5212"}),(0,K.jsxs)("div",{className:"planning-actions",children:[(0,K.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5237\u65B0","aria-label":"\u5237\u65B0\u8BA1\u5212\u6458\u8981",disabled:S||f.pending,onClick:()=>{s(),b(C=>C+1)},children:(0,K.jsx)(Tn,{size:15})}),(0,K.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u6253\u5F00\u8BA1\u5212","aria-label":"\u6253\u5F00\u8BA1\u5212",onClick:()=>t({view:"plans"}),children:(0,K.jsx)(le,{size:16})})]})]}),(0,K.jsxs)("section",{className:"planning-sidebar-section","aria-label":"\u4ECA\u65E5\u8BA1\u5212",children:[(0,K.jsxs)("header",{className:"planning-sidebar-section-heading",children:[(0,K.jsxs)("h3",{children:[(0,K.jsx)(Pe,{size:15,"aria-hidden":"true"}),"\u4ECA\u65E5\u8BA1\u5212"]}),(0,K.jsx)("time",{dateTime:l,children:l.slice(5).replace("-","/")})]}),(0,K.jsxs)("button",{type:"button",className:"planning-sidebar-day-link",onClick:()=>t({date:l}),children:[je(l),(0,K.jsx)(le,{size:13})]}),V(l,6),S&&c.data===null?(0,K.jsx)("p",{className:"planning-muted",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u65E5\u7A0B"}):null,M!==null?(0,K.jsx)("p",{className:"planning-error",role:"alert",children:tn(M)}):null]}),(0,K.jsxs)("section",{className:"planning-sidebar-section","aria-label":"\u4EFB\u52A1",children:[(0,K.jsxs)("header",{className:"planning-sidebar-section-heading",children:[(0,K.jsxs)("h3",{children:[(0,K.jsx)(Ie,{size:15,"aria-hidden":"true"}),"\u4EFB\u52A1"]}),(0,K.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u6253\u5F00\u4EFB\u52A1","aria-label":"\u6253\u5F00\u4EFB\u52A1",onClick:()=>t({view:"tasks"}),children:(0,K.jsx)(le,{size:15})})]}),(0,K.jsx)("div",{className:"planning-sidebar-tiles",children:f.data?.items.map(C=>{let z=R.get(C.item_id),h=z===void 0||z.total_leaf_tasks===0?0:Math.round(100*z.completed_leaf_tasks/z.total_leaf_tasks);return(0,K.jsxs)("button",{type:"button",className:"planning-sidebar-tile is-task",onClick:()=>t({itemId:C.item_id,view:"tasks"}),children:[(0,K.jsxs)("span",{className:"planning-sidebar-tile-heading",children:[(0,K.jsx)("strong",{children:C.title}),(0,K.jsxs)("b",{children:[h,"%"]})]}),(0,K.jsx)("span",{className:"planning-sidebar-progress",role:"progressbar","aria-label":`${C.title} \u603B\u8FDB\u5EA6`,"aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":h,children:(0,K.jsx)("i",{style:{width:`${h}%`}})}),C.task_date?(0,K.jsx)("time",{className:"planning-sidebar-note",dateTime:C.task_date,children:C.task_date}):null]},C.item_id)})}),f.data!==null&&f.data.items.length===0?(0,K.jsx)("p",{className:"planning-muted",children:"\u6682\u65E0\u4EFB\u52A1"}):null,f.pending&&f.data===null?(0,K.jsx)("p",{className:"planning-muted",role:"status",children:"\u6B63\u5728\u8BFB\u53D6\u4EFB\u52A1"}):null,f.error!==null?(0,K.jsx)("p",{className:"planning-error",role:"alert",children:tn(f.error)}):null,f.data?.next_cursor!=null?(0,K.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>t({view:"tasks"}),children:"\u67E5\u770B\u5168\u90E8\u4EFB\u52A1"}):null,r]}),(0,K.jsx)(Ii,{runtime:n,today:l,timeZone:e,refreshIndex:g,onOpen:t}),(0,K.jsxs)("section",{className:"planning-sidebar-section","aria-label":"\u672A\u6765\u8BA1\u5212",children:[(0,K.jsxs)("header",{className:"planning-sidebar-section-heading",children:[(0,K.jsxs)("h3",{children:[(0,K.jsx)(Pe,{size:15,"aria-hidden":"true"}),"\u672A\u6765\u8BA1\u5212"]}),(0,K.jsxs)("label",{className:"planning-sidebar-horizon",children:[(0,K.jsx)("input",{type:"number","aria-label":"\u672A\u6765\u8BA1\u5212\u5929\u6570",min:1,max:90,value:p,onChange:C=>{let z=C.currentTarget.value;d(z);let h=Number(z);Number.isInteger(h)&&h>=1&&h<=90&&(i(h),Mr(n.preferenceScope,h))},onBlur:()=>d(String(o))}),"\u5929"]})]}),A.map(C=>(0,K.jsxs)("div",{className:"planning-sidebar-future-day",children:[(0,K.jsxs)("button",{type:"button",className:"planning-sidebar-day-link",onClick:()=>t({date:C}),children:[je(C),(0,K.jsx)(le,{size:13})]}),V(C,3)]},C)),D?(0,K.jsx)("button",{type:"button",className:"planning-text-button",onClick:()=>t({date:ln(l,1),view:"plans"}),children:"\u67E5\u770B\u672A\u6765\u8BA1\u5212"}):null]}),a]})}var Hn=E(J());function Ua(n){return oa(),(0,Hn.jsx)(yl,{...n},sa(n.runtime))}function yl({runtime:n,timeZone:e=At(),onOpen:t}){let r=Kn(e)(Date.now()).date;return(0,Hn.jsxs)(Or,{runtime:n,timeZone:e,onOpen:t,pendingOperations:(0,Hn.jsx)(Ut,{runtime:n}),children:[(0,Hn.jsxs)("div",{className:"planning-sidebar-create-actions",children:[(0,Hn.jsxs)("button",{type:"button",className:"planning-button",onClick:()=>t({kind:"task",date:r}),children:[(0,Hn.jsx)(Sn,{size:15}),(0,Hn.jsx)(Ie,{size:15}),"\u65B0\u4EFB\u52A1"]}),(0,Hn.jsxs)("button",{type:"button",className:"planning-button",onClick:()=>t({kind:"event",date:r}),children:[(0,Hn.jsx)(Sn,{size:15}),(0,Hn.jsx)(Pe,{size:15}),"\u65B0\u65E5\u7A0B"]}),(0,Hn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u603B\u89C8\u5206\u6790","aria-label":"\u603B\u89C8\u5206\u6790",onClick:()=>t({view:"finance",financeSection:"overview"}),children:(0,Hn.jsx)(Xa,{size:16})}),(0,Hn.jsx)("button",{type:"button",className:"planning-icon-button",title:"\u5F52\u6863","aria-label":"\u5F52\u6863",onClick:()=>t({view:"archive"}),children:(0,Hn.jsx)(De,{size:16})})]}),(0,Hn.jsx)(Jt,{runtime:n})]})}function $r(){let n=!1,e=null,t=new Map;return{registerPage(r){let a={};return n||(e={token:a,layered:r}),()=>{e?.token===a&&(e=null)}},registerEditor(r){let a={};return n||t.set(a,r),()=>{t.delete(a)}},handleBack(){if(n||e===null)throw new Error("planning.back_state_unavailable");if(!e.layered)return!1;if(t.size!==1)throw new Error("planning.back_state_unavailable");return t.values().next().value(),!0},dispose(){n=!0,e=null,t.clear()}}}function Ka(n){if(n===void 0)return;let e=n,t=e.finance;return e.view==="settings"?{view:"finance",financeSection:"records"}:e.view==="finance"&&(e.financeSection==="purchases"||e.financeSection==="overview")||t!==null&&typeof t=="object"&&t.kind==="purchase"?{view:"finance",financeSection:"records"}:n}var da=E(J());function Wa(n,e){if(!e.scopeKey||!e.workspaceId||typeof e.invoke!="function")throw new Error("planning.mobile_host_invalid");let t=Ht(e.scopeKey,e.foreground??!0,e.initialChange),r=Ti(Zi(Sa({scopeKey:e.scopeKey,preferenceScope:e.workspaceId,invoke:async(v,c,y)=>await e.invoke(c,y),subscribeChanged:t.subscribe}),e.invoke,t.receive),e.invoke,t.receive),a=r.subscribeChanged(()=>{}),l;try{l=e.subscribeChanged?.(t.receive)}catch{}let s=(0,Lr.createRoot)(n),o=$r(),i=!1,p=Ka(e.openTarget),d=e.timeZone,g=e.weather,b=null,m=v=>{b=v},N=()=>{if(i)throw new Error("planning.scope_closed");s.render(e.mode==="sidebar"?(0,da.jsx)(Ua,{runtime:r,timeZone:d,onOpen:v=>e.onOpen?.(v)}):(0,da.jsx)(Vt.Provider,{value:o,children:(0,da.jsx)(Ga,{runtime:r,timeZone:d,initialTarget:p,hostHeader:!0,onHeaderChange:e.onHeaderChange,onCreateReady:m,onPickColor:e.onPickColor,weather:g,onSendAnalysis:e.onSendAnalysis,onCalendarOpen:e.onCalendarOpen,onWeatherRange:e.onWeatherRange,onRefreshWeather:e.onRefreshWeather})}))};return N(),{handleBack(){return e.mode==="sidebar"?!1:o.handleBack()},planningChanged(v){return t.receive(v)},setForeground(v){t.setForeground(v)},refresh(){return t.refresh(()=>e.invoke("presentation.change_snapshot",{}))},open(v){p=Ka(v),N()},createPlanningItem(){b?.()},setWeather(v){g=v,N()},setTimeZone(v){new Intl.DateTimeFormat("en",{timeZone:v}),d!==v&&(d=v,N())},dispose(){if(!i){i=!0,o.dispose(),t.dispose();try{l?.()}catch{}a(),r.dispose(),s.unmount()}}}}window.YichenPlanning=Object.freeze({mount:Wa});async function qr(n,e,t,r,a){let l=window.yichenPlanningWeather??await Yn("presentation.weather_snapshot",{}).catch(()=>{}),s=!1,o=0,i=(d,g)=>{let b=++o;Yn(d,g).then(m=>{!s&&b===o&&p.setWeather(m)}).catch(()=>{})},p=Wa(n,{scopeKey:e,workspaceId:t,invoke(d,g){return g===null||typeof g!="object"||Array.isArray(g)?Promise.reject(new Error("planning.payload_invalid")):Yn(d,g)},mode:"page",openTarget:window.yichenPlanningTarget,timeZone:window.yichenPlanningTimeZone,foreground:window.yichenPlanningForeground,initialChange:r,onSendAnalysis:async d=>(await Yn("presentation.analysis",{text:d})).accepted===!0,onHeaderChange:d=>{Yn("presentation.header",d).catch(()=>{})},onPickColor:async d=>(await Yn("presentation.pick_color",{color:d})).color,weather:window.yichenPlanningWeather??l,onCalendarOpen:d=>i("presentation.weather_calendar_open",d),onWeatherRange:d=>i("presentation.weather_snapshot",d),onRefreshWeather:d=>i("presentation.weather_refresh",d)});window.yichenComponent={dispose:()=>{s=!0,o+=1,p.dispose()},handleBack:()=>p.handleBack(),setDisplayPercent(d){n.dataset.displayPercent=String(d)},openPlanningView(d){p.open({view:d})},openPlanningTarget(d){p.open(d)},setTimeZone(d){p.setTimeZone(d)},setWeather(d){o+=1,p.setWeather(d)},createPlanningItem(){p.createPlanningItem()},refresh:()=>p.refresh(),planningChanged:d=>p.planningChanged(d),setForeground:d=>p.setForeground(d)},window.yichenComponent.setDisplayPercent(window.yichenDisplayPercent??a),window.yichenPlanningTimeZone&&p.setTimeZone(window.yichenPlanningTimeZone)}async function Kp(n,e,t){let r=await Yn("presentation.binding"),a=window.yichenPlanningChange??(window.yichenPlanningForeground===!1?void 0:Ia(await Yn("presentation.change_snapshot").catch(()=>null))??void 0);if(e.get("mode")==="sidebar"){let l=$i(n),s=Ht(r.scope_key,window.yichenPlanningForeground??!0,a),o=()=>`${new Date().toDateString()}:${window.yichenPlanningTimeZone??""}`,i=o(),p=window.yichenPlanningForeground??!0,d=0;s.subscribe(()=>l.refresh()),window.yichenComponent={...l,planningChanged:s.receive,setForeground(g){p!==g&&(p=g,d+=1),s.setForeground(g)},async refresh(){if(!p)return;let g=d,b=await s.refresh(()=>Yn("presentation.change_snapshot"));if(!p||g!==d)return;let m=o();!b&&i!==m&&l.refresh(),i=m},dispose(){s.dispose(),l.dispose()}},window.yichenComponent.setDisplayPercent(window.yichenDisplayPercent??t);return}await qr(n,r.scope_key,r.workspace_id,a,t)}export{Kp as start};
