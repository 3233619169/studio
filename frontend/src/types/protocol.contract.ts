import type { components } from '@/api/schema'
import type { PaidPreview, PaidProblem } from './protocol'

type Assert<T extends true> = T
type NoExtraKeys<Projection, Contract> = Exclude<keyof Projection, keyof Contract> extends never
  ? true
  : false

export type PaidPreviewProjectionContract = Assert<
  NoExtraKeys<PaidPreview, components['schemas']['PaidPreview']>
>

export type PaidProblemProjectionContract = Assert<
  NoExtraKeys<PaidProblem, components['schemas']['PaidProblem']>
>
