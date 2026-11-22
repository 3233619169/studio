import createClient from 'openapi-fetch'

import type { paths } from './schema'

/**
 * Typed OpenAPI client generated from the FastAPI contract.
 *
 * New code should prefer this client over hand-written wrappers in
 * `client.ts`: path, query, body and response shapes come from the backend
 * schema, so a contract drift becomes a TypeScript error instead of a runtime
 * 404/422.
 */
export const studioApi = createClient<paths>({
  baseUrl: '',
  credentials: 'include',
})

export type StudioApi = typeof studioApi
