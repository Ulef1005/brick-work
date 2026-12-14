/**
 * Maximum viewport width (CSS px) that uses the phone outline widths.
 */
export const OUTLINE_PHONE_MAX_WIDTH = 760;

/**
 * Outline ink and white-halo widths in CSS pixels at pixel ratio 1.
 */
export const OUTLINE_CSS_WIDTHS = {
  phone: { ink: 2, white: 4.5 },
  desktop: { ink: 3.5, white: 8 },
};

/**
 * Return `{ ink, white }` outline widths in device pixels for `windowWidth` and `pixelRatio`.
 */
export function outlineWidths({ pixelRatio = 1, windowWidth = 0 } = {}) {
  const ratio = Number.isFinite(pixelRatio) && pixelRatio > 0 ? pixelRatio : 1;
  const pair = windowWidth <= OUTLINE_PHONE_MAX_WIDTH
    ? OUTLINE_CSS_WIDTHS.phone
    : OUTLINE_CSS_WIDTHS.desktop;
  return { ink: pair.ink * ratio, white: pair.white * ratio };
}

/**
 * Return `{ outlined, depthTest }` for a piece look (`role`, `outline`), `loose` flag, and `tapped` state.
 */
export function outlinePiece({ role = 'solid', outline = false, loose = false, tapped = false } = {}) {
  const outlined = role === 'marked' && outline === true && !loose;
  return { outlined, depthTest: outlined ? !tapped : true };
}
