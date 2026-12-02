import assert from 'node:assert/strict'
import {after, before, test} from 'node:test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {execFileSync} from 'node:child_process'
import {
  NbtFile, NbtCompound, NbtInt, NbtShort, NbtString,
  NbtByteArray, NbtList, NbtLongArray,
} from 'deepslate'

const runtime = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const facings = ['north', 'east', 'south', 'west']
// 从实心邻块指向切石机；切石机完整底面对应的 +Y 不属于可透视面。
const visibleDirections = [[1,0,0], [-1,0,0], [0,0,1], [0,0,-1], [0,-1,0]]
const contacts = facings.flatMap(facing => visibleDirections.map(dir => ({facing, dir})))
let temp
const converted = new Map()

function writeProjection(filename, blocks, size, format) {
  const states = ['minecraft:air', ...new Set(blocks.map(b => b.state))]
  const ids = new Map(states.map((state, i) => [state, i]))
  const indices = new Array(size[0] * size[1] * size[2]).fill(0)
  for (const {p:[x,y,z], state} of blocks) indices[x + size[0] * (z + size[2] * y)] = ids.get(state)
  const file = NbtFile.create({compression:'gzip'})
  if (format === 'schem') {
    const palette = new NbtCompound()
    states.forEach((state, i) => palette.set(state, new NbtInt(i)))
    const encoded = []
    for (let value of indices) {
      do {
        let byte = value & 127
        value >>>= 7
        if (value) byte |= 128
        encoded.push(byte)
      } while (value)
    }
    file.root.set('Version', new NbtInt(2))
      .set('Width', new NbtShort(size[0])).set('Height', new NbtShort(size[1])).set('Length', new NbtShort(size[2]))
      .set('Palette', palette).set('BlockData', new NbtByteArray(encoded))
  } else {
    const palette = states.map(state => {
      const [id, properties] = state.replace(']', '').split('[')
      const entry = new NbtCompound().set('Name', new NbtString(id))
      if (properties) {
        const props = new NbtCompound()
        for (const pair of properties.split(',')) {
          const [key, value] = pair.split('=')
          props.set(key, new NbtString(value))
        }
        entry.set('Properties', props)
      }
      return entry
    })
    const bits = Math.max(2, Math.ceil(Math.log2(states.length)))
    const longs = new Array(Math.ceil(indices.length * bits / 64)).fill(0n)
    const mask = (1n << 64n) - 1n
    indices.forEach((index, i) => {
      const bit = i * bits, word = Math.floor(bit / 64), offset = bit % 64
      longs[word] |= (BigInt(index) << BigInt(offset)) & mask
      if (offset + bits > 64) longs[word + 1] |= BigInt(index) >> BigInt(64 - offset)
    })
    const vector = values => new NbtCompound(new Map(['x','y','z'].map((key, i) => [key, new NbtInt(values[i])])))
    const region = new NbtCompound().set('Position', vector([0,0,0])).set('Size', vector(size))
      .set('BlockStatePalette', new NbtList(palette)).set('BlockStates', new NbtLongArray(longs))
    file.root.set('Version', new NbtInt(6)).set('Regions', new NbtCompound().set('Contacts', region))
  }
  fs.writeFileSync(filename, Buffer.from(file.write()))
}

function convert(name, blocks, size, format, preserve = false) {
  const stem = `${name}-${format}-${preserve ? 'preserve' : 'default'}`
  const input = path.join(temp, `${stem}.${format}`)
  writeProjection(input, blocks, size, format)
  execFileSync(process.execPath, [
    process.env.M2B_TEST_CONVERTER ?? path.join(runtime, 'src/batch-obj-export.mjs'),
    'import', '--input', input, '--output', path.join(temp, stem), '--format', 'obj',
    '--cull-translucent-overlap', ...(preserve ? ['--preserve-adjacent-faces'] : []),
  ], {cwd:runtime, timeout:30000, stdio:'pipe', windowsHide:true})
  const vertices = [], faces = []
  let material = ''
  for (const line of fs.readFileSync(path.join(temp, stem, stem, `${stem}.obj`), 'utf8').split('\n')) {
    const [tag, ...values] = line.trim().split(/\s+/)
    if (tag === 'v') vertices.push(values.map(Number))
    else if (tag === 'usemtl') material = values[0]
    else if (tag === 'f') faces.push({material, p:values.map(ref => vertices[Number(ref.split('/')[0]) - 1])})
  }
  return faces
}

function contactTriangles(faces, center, dir) {
  const axis = dir.findIndex(n => n !== 0), plane = center[axis] + (dir[axis] > 0 ? 1 : 0)
  return faces.filter(face => face.material === 'diamond_block' && face.p.every(point =>
    Math.abs(point[axis] - plane) < 1e-6 && point.every((n, k) => n >= center[k] - 1e-6 && n <= center[k] + 1 + 1e-6)))
}

before(() => {
  temp = fs.mkdtempSync(path.join(os.tmpdir(), 'm2b-stonecutter-'))
  // 固定导出坐标原点，避免非空气包围盒自动归零影响接触面的坐标断言。
  const blocks = [{p:[0,0,0], state:'minecraft:bedrock'}]
  contacts.forEach((contact, i) => {
    contact.center = [i * 4 + 1, 1, 1]
    blocks.push({p:contact.center, state:'minecraft:diamond_block'}, {
      p:contact.center.map((n, k) => n + contact.dir[k]),
      state:`minecraft:stonecutter[facing=${contact.facing}]`,
    })
  })
  for (const format of ['schem', 'litematic']) {
    converted.set(format, convert('contacts', blocks, [contacts.length * 4,3,3], format))
  }
})
after(() => {
  if (temp && path.dirname(temp) === os.tmpdir() && path.basename(temp).startsWith('m2b-stonecutter-')) {
    fs.rmSync(temp, {recursive:true, force:true})
  }
})

for (const format of ['schem', 'litematic']) {
  for (const facing of facings) test(`${format}：${facing} 切石机不得删除五个可透视方向的邻面`, () => {
    for (const contact of contacts.filter(c => c.facing === facing)) {
      assert.equal(contactTriangles(converted.get(format), contact.center, contact.dir).length, 2,
        `切石机 ${facing}，方向 ${contact.dir}，邻块整面被误删`)
    }
  })

  test(`${format}：完整实心方块之间仍然剔除遮挡面`, () => {
    const output = convert('solid-control', [
      {p:[0,0,0], state:'minecraft:bedrock'},
      {p:[1,1,1], state:'minecraft:diamond_block'}, {p:[2,1,1], state:'minecraft:stone'},
    ], [4,3,3], format)
    assert.equal(contactTriangles(output, [1,1,1], [1,0,0]).length, 0)
    assert.equal(output.filter(f => f.material === 'diamond_block').length, 10)
  })

  test(`${format}：超过五千块时不能穿过切石机删除整个邻块`, () => {
    const center = [1,1,1]
    const blocks = [{p:center, state:'minecraft:diamond_block'}, {p:[2,1,1], state:'minecraft:stonecutter[facing=north]'}]
    for (const dir of [[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]]) {
      blocks.push({p:center.map((n, k) => n + dir[k]), state:'minecraft:stone'})
    }
    for (let x = 5; x < 5000; x++) blocks.push({p:[x,0,0], state:'minecraft:stone'})
    const output = convert('large', blocks, [5000,3,3], format)
    assert.equal(output.filter(f => f.material === 'diamond_block').length, 2)
    assert.equal(contactTriangles(output, center, [1,0,0]).length, 2)
  })

  test(`${format}：插件保留邻面参数继续保留完整邻块`, () => {
    const output = convert('plugin', [
      {p:[0,0,0], state:'minecraft:bedrock'},
      {p:[1,1,1], state:'minecraft:diamond_block'}, {p:[2,1,1], state:'minecraft:stonecutter[facing=north]'},
    ], [4,3,3], format, true)
    assert.equal(output.filter(f => f.material === 'diamond_block').length, 12)
    assert.equal(contactTriangles(output, [1,1,1], [1,0,0]).length, 2)
  })
}
