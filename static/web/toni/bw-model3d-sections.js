export const SECTION_TINTS = {
  complete: 0x7334cf,
  missing: 'stripes',   // #1725, frame 113: a pattern, not a colour (dark read as a real colour on a black set)
  damaged: 'dots',
  untied: 0xe4e6e2,
};

/**
 * Parse a sections JSON string into `{ sections, section_of }`, or null on invalid input.
 */
export function parseSections(text) {
  if (typeof text !== 'string' || !text) return null;
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return null;
  }
  if (
    !parsed
    || typeof parsed !== 'object'
    || Array.isArray(parsed)
    || !Array.isArray(parsed.sections)
    || !Array.isArray(parsed.section_of)
  ) {
    return null;
  }
  return { sections: parsed.sections, section_of: parsed.section_of };
}

/**
 * Map each instance's sub-model index in `instSubs` to a section tint (a hex, a pattern name, or null).
 */
export function sectionTints(data, instSubs) {
  if (!Array.isArray(instSubs)) return [];
  if (!data || !Array.isArray(data.sections) || !Array.isArray(data.section_of)) {
    return instSubs.map(() => null);
  }
  const { sections, section_of: sectionOf } = data;
  return instSubs.map(sub => {
    const pos = sectionOf[sub];
    if (pos == null) return null;
    const section = sections[pos];
    if (!section || typeof section !== 'object') return null;
    const status = section.status;
    return Object.prototype.hasOwnProperty.call(SECTION_TINTS, status)
      ? SECTION_TINTS[status]
      : null;
  });
}

/**
 * What a batch needs to tint its solid pieces: a mesh without per-instance colours needs a white base, so the
 * instance colour given to it is the colour shown.
 */
export function tintPlan(tints, hasInstanceColor) {
  const needsWhiteBase = !hasInstanceColor && Array.isArray(tints) && tints.some(t => typeof t === 'number');
  return { needsWhiteBase };
}
