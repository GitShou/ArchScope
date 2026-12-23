// Synthetic UI measurements. Read the built UI on loopback, intercept all API requests.
const {chromium}=require("playwright")
const os=require("node:os")
const {performance}=require("node:perf_hooks")
const nodes={}
for(let i=0;i<10000;i++){
 const id="n"+i
 nodes[id]={id,logical_id:"worker"+i,repository:"repo"+(i%30),type:i%2?"AWS::Lambda::Function":"AWS::DynamoDB::Table",source:{template:"synthetic.tf",line:i+1}}
}
const data=JSON.stringify({nodes,diagnostics:[],code_operations:[],edges:Array.from({length:50000},(_,i)=>({source_id:"n"+(i%10000),target_id:"n"+((i+1+Math.floor(i/10000)*2)%10000),status:"confirmed",kind:"DATA_ACCESS"}))})
async function main(){
 const browser=await chromium.launch({channel:"chrome"})
 try{
 const page=await browser.newPage({viewport:{width:1440,height:900}})
 page.setDefaultTimeout(12000)
 page.on("pageerror",e=>console.error(e.message))
 const port=Number(process.env.HISTORY_PORT)
 if(!port)await page.route("**/api/**",route=>{
 const url=new URL(route.request().url())
 if(url.pathname==="/api/runs")return route.fulfill({json:{repo:"synthetic",runs:[{id:1,stamp:"2026-01-01",count:10000,partial:0}]}})
 if(url.pathname==="/api/runs/1")return route.fulfill({body:data,contentType:"application/json"})
 return route.fulfill({json:{}})
 })
 const times={page:[],filter:[],summary:[]}
 const t=performance.now()
 await page.goto("http://127.0.0.1:"+(port||8765)+"/")
 await page.waitForSelector("svg g[data-boundary=Summary]")
 console.log("cold",performance.now()-t)
 const filter=page.getByLabel("図を絞り込み")
 const frames=()=>page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))))
 for(let i=0;i<20;i++){
 let start=performance.now()
 await filter.fill("worker9999")
 await page.locator('svg g[aria-label="worker9999"]').waitFor()
 await frames()
 times.filter.push(performance.now()-start)
 start=performance.now()
 await filter.fill("")
 await page.waitForSelector("svg g[data-boundary=Summary]")
 await frames()
 times.summary.push(performance.now()-start)
 start=performance.now()
 if(port){
 await page.getByLabel("解析履歴").selectOption(i%2?"2":"1")
 await page.waitForFunction(size=>document.querySelectorAll("svg g[data-index]").length===size,i%2?2:3)
 }else await page.reload()
 await page.waitForSelector("svg g[data-boundary=Summary]")
 await frames()
 times.page.push(performance.now()-start)
 }
 console.log(JSON.stringify({platform:os.release(),cpu:os.cpus()[0].model,ramGB:Math.round(os.totalmem()/2**30),browser:browser.version(),ms:times,p95:Object.fromEntries(Object.entries(times).map(([k,v])=>[k,v.slice().sort((a,b)=>a-b)[18]]))}))
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
