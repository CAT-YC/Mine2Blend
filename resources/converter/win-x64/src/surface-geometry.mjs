// 保留模型正反及发光语义，将同一方块中的薄片表达为单份几何。
const position = v => [v.pos.x,v.pos.y,v.pos.z]
const key = p => p.map(n=>Math.round(n*1e6)).join(',')
const uv = v => v.texture ? [...v.texture] : [0,0]
const dot = (a,b) => a.reduce((s,v,i)=>s+v*b[i],0)
const colorKey = q => (q.vertices()[0]?.color??[1,1,1]).map(n=>Math.round(n*1e6)).join(',')
function normal(q) {
 const [a,b,c]=q.vertices().map(position),u=b.map((v,i)=>v-a[i]),v=c.map((n,i)=>n-a[i])
 const n=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]],length=Math.hypot(...n)
 return length>1e-10?n.map(v=>v/length):null
}

export function decorateBlockModel(model) {
 const original=model.getElementMesh
 model.getElementMesh=function(element,atlas,cull,getTint) {
  const mesh=original.call(this,element,atlas,cull,getTint)
  const faces=['up','down','south','north','east','west'].map(name=>element.faces?.[name])
    .filter(face=>face?.texture&&(!face.cullface||!cull[face.cullface]))
  mesh.quads.forEach((quad,i)=>{
   quad.m2bLightEmission=Math.max(0,Math.min(15,Number(element.light_emission)||0))
   quad.m2bTextureId=faces[i]?this.getTexture(faces[i].texture):''
  })
  return mesh
 }
 return model
}

function mappedUV(target,source) {
 if(!source) return target.vertices().map(uv)
 const points=new Map(source.vertices().map(v=>[key(position(v)),uv(v)]))
 return target.vertices().map(v=>points.get(key(position(v)))??uv(v))
}

function mergeCellGroups(validEntries, out, includeGeometryKeyPrefix) {
 const groups=new Map()
 validEntries.forEach((item,index)=>{
  if(!item.entry.position)return
  const geometry=item.entry.quad.vertices().map(v=>key(position(v))).sort().join(';')
  const groupKey=includeGeometryKeyPrefix
   ?[item.entry.section,item.entry.blockId,item.entry.position.join(','),geometry].join('|')
   :geometry
  let list=groups.get(groupKey)
  if(!list){list=[];groups.set(groupKey,list)}
  list.push({entry:item.entry,index,n:item.n})
 })
 const removed=new Set()
 for(const group of groups.values()) {
  const first=group.find(x=>!x.entry.quad.m2bLightEmission)??group[0]
  const front=group.filter(x=>dot(first.n,x.n)>.99999)
  const back=group.filter(x=>dot(first.n,x.n)<-.99999)
  if(front.length+back.length!==group.length)continue
  const frontBase=front.filter(x=>!x.entry.quad.m2bLightEmission)
  const backBase=back.filter(x=>!x.entry.quad.m2bLightEmission)
  const frontEmit=front.filter(x=>x.entry.quad.m2bLightEmission>0)
  const backEmit=back.filter(x=>x.entry.quad.m2bLightEmission>0)
  // 同向普通叠层（红石等）有独立材质语义，不作坐标去重。
  if(frontBase.length>1||backBase.length>1||frontEmit.length>1||backEmit.length>1)continue
  const primary=frontBase[0]??frontEmit[0]
  const reverse=backBase[0]??backEmit[0]
  if(!primary)continue
  if(reverse&&colorKey(primary.entry.quad)!==colorKey(reverse.entry.quad))continue
  const emission=frontEmit[0]?.entry.quad,backEmission=backEmit[0]?.entry.quad??(backBase.length?null:emission)
  if(group.length===1&&!emission)continue
  const quad=primary.entry.quad
  quad.m2bSurface={backUV:mappedUV(quad,reverse?.entry.quad),
    emissionFrontUV:mappedUV(quad,emission),emissionBackUV:mappedUV(quad,backEmission),
    strengthFront:(emission?.m2bLightEmission??0)/15,strengthBack:(backEmission?.m2bLightEmission??0)/15}
  for(const item of group)if(item!==primary)removed.add(item.index)
 }
 for(let i=0;i<validEntries.length;i++){
  if(!removed.has(i))out.push(validEntries[i].entry)
 }
}

function cleanSingleCellEntries(cellEntries, out) {
 const validEntries=[]
 let hasEmission=false
 for(let i=0;i<cellEntries.length;i++){
  const entry=cellEntries[i]
  const n=normal(entry.quad)
  if(!n)continue
  if(entry.quad.m2bLightEmission>0)hasEmission=true
  validEntries.push({entry,n})
 }
 if(validEntries.length===0)return
 if(validEntries.length===1&&!hasEmission){
  out.push(validEntries[0].entry)
  return
 }
 // 快路径：同格内无发光层且无四顶点中心重合（常见方块 6 个外表面），免分配 geometry 字符串
 if(!hasEmission){
  let hasDuplicateCenter=false
  if(validEntries.length>1){
   const sums=new Set()
   for(let i=0;i<validEntries.length;i++){
    const verts=validEntries[i].entry.quad.vertices()
    let sx=0,sy=0,sz=0
    for(let k=0;k<verts.length;k++){
     sx+=verts[k].pos.x;sy+=verts[k].pos.y;sz+=verts[k].pos.z
    }
    const sig=`${Math.round(sx*1e4)},${Math.round(sy*1e4)},${Math.round(sz*1e4)}`
    if(sums.has(sig)){hasDuplicateCenter=true;break}
    sums.add(sig)
   }
  }
  if(!hasDuplicateCenter){
   for(let i=0;i<validEntries.length;i++)out.push(validEntries[i].entry)
   return
  }
 }
 mergeCellGroups(validEntries, out, false)
}

function cleanSurfacesGlobal(entries) {
 const validEntries=[]
 for(let i=0;i<entries.length;i++){
  const entry=entries[i]
  const n=normal(entry.quad)
  if(n)validEntries.push({entry,n})
 }
 const out=[]
 mergeCellGroups(validEntries, out, true)
 return out
}

export function cleanSurfaces(entries) {
 if(entries.length===0)return []
 // 若输入按 (section, blockId, position) 连续分块，则逐格流式清理，避免千万级全局 Map OOM；
 // 若存在同格条目被打断的乱序输入，则回退全局分组合并确保语义 100% 一致。
 const seenCellKeys=new Set()
 let lastKey=null
 let contiguous=true
 for(let i=0;i<entries.length;i++){
  const entry=entries[i]
  if(!entry.position)continue
  const cellKey=`${entry.section}|${entry.blockId}|${entry.position[0]},${entry.position[1]},${entry.position[2]}`
  if(cellKey!==lastKey){
   if(seenCellKeys.has(cellKey)){
    contiguous=false
    break
   }
   seenCellKeys.add(cellKey)
   lastKey=cellKey
  }
 }
 seenCellKeys.clear()
 if(!contiguous){
  return cleanSurfacesGlobal(entries)
 }

 const out=[]
 let runKey=null
 let runEntries=[]
 for(let i=0;i<entries.length;i++){
  const entry=entries[i]
  if(!entry.position){
   if(runEntries.length>0){
    cleanSingleCellEntries(runEntries, out)
    runEntries=[]
    runKey=null
   }
   if(normal(entry.quad))out.push(entry)
   continue
  }
  const cellKey=`${entry.section}|${entry.blockId}|${entry.position[0]},${entry.position[1]},${entry.position[2]}`
  if(cellKey!==runKey){
   if(runEntries.length>0){
    cleanSingleCellEntries(runEntries, out)
    runEntries=[]
   }
   runKey=cellKey
  }
  runEntries.push(entry)
 }
 if(runEntries.length>0){
  cleanSingleCellEntries(runEntries, out)
 }
 return out
}
