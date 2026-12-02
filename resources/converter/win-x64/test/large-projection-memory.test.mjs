import assert from 'node:assert/strict'
import { test } from 'node:test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { execFileSync } from 'node:child_process'
import { NbtFile, NbtCompound, NbtInt, NbtShort, NbtByteArray, Quad, Vector } from 'deepslate'
import { cullTranslucentContactFaces } from '../src/contact-culling.mjs'
import { cleanSurfaces } from '../src/surface-geometry.mjs'

const runtime = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const converter = path.join(runtime, 'src', 'batch-obj-export.mjs')

function makeAxisQuad(pos, normalAxis, nSign) {
  const [x, y, z] = pos
  const pts = normalAxis === 0
    ? (nSign > 0 ? [[x + 1, y, z], [x + 1, y + 1, z], [x + 1, y + 1, z + 1], [x + 1, y, z + 1]] : [[x, y, z], [x, y, z + 1], [x, y + 1, z + 1], [x, y + 1, z]])
    : normalAxis === 1
      ? (nSign > 0 ? [[x, y + 1, z], [x, y + 1, z + 1], [x + 1, y + 1, z + 1], [x + 1, y + 1, z]] : [[x, y, z], [x + 1, y, z], [x + 1, y, z + 1], [x, y, z + 1]])
      : (nSign > 0 ? [[x, y, z + 1], [x + 1, y, z + 1], [x + 1, y + 1, z + 1], [x, y + 1, z + 1]] : [[x, y, z], [x, y + 1, z], [x + 1, y + 1, z], [x + 1, y, z]])
  return Quad.fromPoints(...pts.map(p => new Vector(...p)))
    .setColor([1, 1, 1])
    .setTexture([0, 0, 1, 0, 1, 1, 0, 1], [0, 0, 1, 1])
}

test('cullTranslucentContactFaces：纯不透明输入零改动且不裁切不透明内面', () => {
  const entries = [
    { quad: makeAxisQuad([0, 0, 0], 0, 1), blockId: 'minecraft:stone', section: 'blocks', position: [0, 0, 0] },
    { quad: makeAxisQuad([1, 0, 0], 0, -1), blockId: 'minecraft:cobblestone', section: 'blocks', position: [1, 0, 0] },
  ]
  const out = cullTranslucentContactFaces(entries)
  assert.equal(out.length, 2)
  assert.strictEqual(out[0], entries[0])
  assert.strictEqual(out[1], entries[1])
})

test('cullTranslucentContactFaces：相邻玻璃与石头仅裁除玻璃接触面并保序保留石头面', () => {
  const entries = [
    { quad: makeAxisQuad([0, 0, 0], 0, 1), blockId: 'minecraft:glass', section: 'blocks', position: [0, 0, 0] },
    { quad: makeAxisQuad([1, 0, 0], 0, -1), blockId: 'minecraft:stone', section: 'blocks', position: [1, 0, 0] },
    { quad: makeAxisQuad([1, 0, 0], 0, 1), blockId: 'minecraft:stone', section: 'blocks', position: [1, 0, 0] },
  ]
  const out = cullTranslucentContactFaces(entries)
  assert.equal(out.length, 2)
  assert.equal(out[0].blockId, 'minecraft:stone')
  assert.equal(out[1].blockId, 'minecraft:stone')
})

test('cleanSurfaces：连续分块输入与乱序输入产出一致，保留双面发光信息', () => {
  const pts = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
  const frontA = Quad.fromPoints(...pts.map(p => new Vector(...p))).setColor([1, 1, 1]).setTexture([0, 0, 1, 0, 1, 1, 0, 1], [0, 0, 1, 1])
  const backA = Quad.fromPoints(...[...pts].reverse().map(p => new Vector(...p))).setColor([1, 1, 1]).setTexture([0.2, 0.2, 0.4, 0.2, 0.4, 0.4, 0.2, 0.4], [0.2, 0.2, 0.4, 0.4])
  backA.m2bLightEmission = 12
  const plainB = makeAxisQuad([2, 0, 0], 1, 1)

  const contiguous = [
    { quad: frontA, blockId: 'minecraft:test_leaf', section: 'blocks', position: [0, 0, 0] },
    { quad: backA, blockId: 'minecraft:test_leaf', section: 'blocks', position: [0, 0, 0] },
    { quad: plainB, blockId: 'minecraft:stone', section: 'blocks', position: [2, 0, 0] },
  ]
  const interleaved = [
    contiguous[0],
    contiguous[2],
    contiguous[1],
  ]

  const resContig = cleanSurfaces(contiguous)
  const resInter = cleanSurfaces(interleaved)
  assert.equal(resContig.length, 2)
  assert.equal(resInter.length, 2)
  assert.equal(resContig[0].quad.m2bSurface.strengthBack, 12 / 15)
  assert.equal(resInter[0].quad.m2bSurface.strengthBack, 12 / 15)
})

test('超大投影阈值自动启用实心内部面剔除，未超阈值保持保留邻面参数', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'm2b-large-limit-'))
  try {
    // 3x3x3 实心石头（27 块）：中心块被 6 面完全包围
    const palette = new NbtCompound()
    palette.set('minecraft:stone', new NbtInt(0))
    const blockData = new Array(27).fill(0)
    const schem = NbtFile.create({ compression: 'gzip' })
    schem.root
      .set('Version', new NbtInt(2))
      .set('Width', new NbtShort(3))
      .set('Height', new NbtShort(3))
      .set('Length', new NbtShort(3))
      .set('Palette', palette)
      .set('BlockData', new NbtByteArray(blockData))
    const input = path.join(temp, 'cube3.schem')
    fs.writeFileSync(input, Buffer.from(schem.write()))

    const outSmallLimit = path.join(temp, 'out-culled')
    const metaCulled = path.join(outSmallLimit, 'metadata.json')
    execFileSync(
      process.execPath,
      [converter, 'import', '--input', input, '--output', outSmallLimit, '--metadata-json', metaCulled, '--preserve-adjacent-faces', '--preserve-adjacent-faces-limit', '10', '--cull-translucent-overlap'],
      { cwd: runtime }
    )
    const culledJson = JSON.parse(fs.readFileSync(metaCulled, 'utf8')).outputs[0]
    assert.equal(culledJson.autoCulledLargeProjection, true)
    assert.equal(culledJson.effectivePreserveAdjacentFaces, false)
    assert.equal(culledJson.faceCount, 54) // 仅外表面 9 * 6 = 54 面

    const outKept = path.join(temp, 'out-kept')
    const metaKept = path.join(outKept, 'metadata.json')
    execFileSync(
      process.execPath,
      [converter, 'import', '--input', input, '--output', outKept, '--metadata-json', metaKept, '--preserve-adjacent-faces', '--preserve-adjacent-faces-limit', '100', '--cull-translucent-overlap'],
      { cwd: runtime }
    )
    const keptJson = JSON.parse(fs.readFileSync(metaKept, 'utf8')).outputs[0]
    assert.equal(keptJson.autoCulledLargeProjection, false)
    assert.equal(keptJson.effectivePreserveAdjacentFaces, true)
    assert.equal(keptJson.faceCount, 27 * 6)
  } finally {
    fs.rmSync(temp, { recursive: true, force: true })
  }
})
