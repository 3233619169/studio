import { readFile, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const { compileFromFile } = require('json-schema-to-typescript')
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const schema = resolve(root, 'contracts/studio-api.schema.json')
const output = resolve(root, 'src/types/api.generated.ts')
const generated = await compileFromFile(schema, {
  bannerComment: '/* Generated from contracts/studio-api.schema.json. Do not edit by hand. */',
  style: { singleQuote: true },
})

if (process.argv.includes('--check')) {
  const current = await readFile(output, 'utf8').catch(() => '')
  if (current !== generated) {
    process.stderr.write('Generated API types are stale. Run pnpm run generate:contracts.\n')
    process.exitCode = 1
  }
} else {
  await writeFile(output, generated, 'utf8')
}
