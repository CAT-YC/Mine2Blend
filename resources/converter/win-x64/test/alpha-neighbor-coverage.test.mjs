import assert from 'node:assert/strict'
import {before, after, test} from 'node:test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFileSync} from 'node:child_process'
import {NbtFile, NbtCompound, NbtInt, NbtShort, NbtByteArray} from 'deepslate'

const runtime = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const targets = ['beacon', 'bush', 'closed_eyeblossom', 'leaf_litter', 'open_eyeblossom',
  'resin_clump', 'sculk_shrieker', 'spawner', 'trial_spawner', 'vault', 'wither_rose']
const directions = [[1,0,0], [-1,0,0], [0,1,0], [0,-1,0], [0,0,1], [0,0,-1]]
const cases = targets.flatMap(id => directions.map(dir => ({id, dir})))
let temp
const outputs = new Map()

function schematic(name, blocks, size) {
  const states = ['minecraft:air', ...new Set(blocks.map(b => b.state))]
  const ids = new Map(states.map((state, index) => [state, index]))
  const palette = new NbtCompound()
  states.forEach((state, index) => palette.set(state, new NbtInt(index)))
  const data = new Array(size[0] * size[1] * size[2]).fill(0)
  for (const {p:[x,y,z], state} of blocks) data[x + size[0] * (z + size[2] * y)] = ids.get(state)
  const encoded = []
  for (let value of data) {
    do {
      let byte = value & 127
      value >>>= 7
      if (value) byte |= 128
      encoded.push(byte)
    } while (value)
  }
  const nbt = NbtFile.create({compression:'gzip'})
  nbt.root.set('Version', new NbtInt(2)).set('Width', new NbtShort(size[0]))
    .set('Height', new NbtShort(size[1])).set('Length', new NbtShort(size[2]))
    .set('Palette', palette).set('BlockData', new NbtByteArray(encoded))
  fs.writeFileSync(path.join(temp, name + '.schem'), Buffer.from(nbt.write()))
}

function convert(name, preserve = false) {
  const folder = path.join(temp, name + (preserve ? '-plugin' : '-default'))
  execFileSync(process.execPath, [process.env.M2B_TEST_CONVERTER ?? path.join(runtime, 'src/batch-obj-export.mjs'),
    'import', '--input', path.join(temp, name + '.schem'), '--output', folder, '--format', 'obj',
    '--cull-translucent-overlap', ...(preserve ? ['--preserve-adjacent-faces'] : [])],
  {cwd:runtime, timeout:30000, stdio:'pipe', windowsHide:true})
  const vertices = [], faces = []
  let material = ''
  for (const line of fs.readFileSync(path.join(folder, name, name + '.obj'), 'utf8').split('\n')) {
    const [tag, ...values] = line.trim().split(/\s+/)
    if (tag === 'v') vertices.push(values.map(Number))
    else if (tag === 'usemtl') material = values[0]
    else if (tag === 'f' && material === 'diamond_block') faces.push(values.map(ref => vertices[Number(ref.split('/')[0]) - 1]))
  }
  return faces
}

function contactFaces(faces, center, dir) {
  const axis = dir.findIndex(n => n), plane = center[axis] + (dir[axis] > 0 ? 1 : 0)
  return faces.filter(face => face.every(point => Math.abs(point[axis] - plane) < 1e-6
    && point.every((n, i) => n >= center[i] - 1e-6 && n <= center[i] + 1 + 1e-6)))
}

before(() => {
  temp = fs.mkdtempSync(path.join(os.tmpdir(), 'm2b-alpha-neighbors-'))
  const blocks = [{p:[0,0,0], state:'minecraft:bedrock'}]
  cases.forEach((c, index) => {
    c.center = [index * 4 + 2, 2, 2]
    blocks.push({p:c.center, state:'minecraft:diamond_block'},
      {p:c.center.map((n, k) => n + c.dir[k]), state:'minecraft:' + c.id})
  })
  schematic('contacts', blocks, [cases.length * 4 + 4,5,5])
  outputs.set('default', convert('contacts'))
  outputs.set('plugin', convert('contacts', true))
})
after(() => {
  if (temp && path.dirname(temp) === os.tmpdir() && path.basename(temp).startsWith('m2b-alpha-neighbors-')) {
    fs.rmSync(temp, {recursive:true, force:true})
  }
})

for (const id of targets) {
  test(`${id} 默认转换不得将镂空邻块当整块遮挡物`, () => {
    for (const c of cases.filter(c => c.id === id)) {
      assert.equal(contactFaces(outputs.get('default'), c.center, c.dir).length, 2, `${id} ${c.dir} 邻面被误删`)
    }
  })
  test(`${id} 正式保留参数继续保留六向邻块面`, () => {
    for (const c of cases.filter(c => c.id === id)) assert.equal(contactFaces(outputs.get('plugin'), c.center, c.dir).length, 2)
  })
}

test('大投影的整块优化不能穿过新覆盖的镂空方块删除中心块', () => {
  const blocks = []
  const centers = targets.map((id, i) => {
    const center = [i * 4 + 2, 3, 3]
    blocks.push({p:center, state:'minecraft:diamond_block'})
    directions.forEach((dir, index) => blocks.push({p:center.map((n, k) => n + dir[k]), state:'minecraft:' + (index === 0 ? id : 'stone')}))
    return center
  })
  for (let x = 0; x < 5000; x++) blocks.push({p:[x,0,0], state:'minecraft:stone'})
  schematic('large', blocks, [5000,5,5])
  const faces = convert('large')
  centers.forEach((center, i) => assert.equal(contactFaces(faces, center, [1,0,0]).length, 2, targets[i]))
  assert.equal(faces.length, 22)
})

test('真正的完整实心方块之间继续剔除内部面', () => {
  schematic('solid', [{p:[0,0,0], state:'minecraft:bedrock'}, {p:[1,1,1], state:'minecraft:diamond_block'},
    {p:[2,1,1], state:'minecraft:stone'}], [4,3,3])
  const faces = convert('solid')
  assert.equal(contactFaces(faces, [1,1,1], [1,0,0]).length, 0)
  assert.equal(faces.length, 10)
})
