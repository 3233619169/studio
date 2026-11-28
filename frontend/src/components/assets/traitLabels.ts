import type { RegistryCharacterTrait } from "@/types"

/** CharacterTrait.category 的展示名（与 studio_core.contracts.TraitCategory 同源枚举） */
export const TRAIT_CATEGORY_LABEL: Record<string, string> = {
  gait_disability: "步态残障",
  posture_body: "体态",
  micro_habit: "微习惯",
  vocal_speech: "发声语言",
  prop_dependency: "随身绑定",
  sensory_limit: "感知缺陷",
}

/** CharacterTrait.triggers 的展示名（与 TraitTrigger 同源枚举） */
export const TRAIT_TRIGGER_LABEL: Record<string, string> = {
  locomotion: "移动",
  standing: "站立",
  hand_action: "手部动作",
  speaking: "说话",
  listening: "倾听",
  closeup_face: "面部特写",
  always: "恒定",
}

export type TraitTriggerKey = NonNullable<RegistryCharacterTrait["triggers"]>[number]

export const TRAIT_TRIGGER_KEYS = Object.keys(TRAIT_TRIGGER_LABEL) as TraitTriggerKey[]

export function traitLifecycleText(trait: RegistryCharacterTrait): string {
  const since = `第 ${trait.since.chapter} 章`
  if (trait.clear?.chapter) {
    return `${since} – 第 ${trait.clear.chapter} 章（已康复）`
  }
  return `${since}起`
}
