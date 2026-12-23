/* Shared screen widths: the named media queries of the browser pages (#1786). */
(() => {
  'use strict';
  const root = typeof window !== 'undefined' ? window : globalThis;
  // Used by: phoneOnly (bw-add, bw-build-scout, bw-collection); tabletUp (remaining); figuresOpen (bw-figures);
  // instructionsPhone (bw-instructions); panelOverlay (bw-checker, bw-collection, bw-prices); panelOverlayFine (bw-planning-order);
  // desktop (bw-build-scout, bw-collection, bw-inventory, bw-sell).
  root.BrickWidths = {
    // Phone layout only.
    phoneOnly: '(max-width: 767px)',
    // Tablet layout and wider.
    tabletUp: '(min-width: 768px)',
    // Figures shown open.
    figuresOpen: '(min-width: 701px)',
    // Instructions on a phone.
    instructionsPhone: '(max-width: 700px)',
    // Panel shown as an overlay.
    panelOverlay: '(max-width: 1023px)',
    // Panel shown as an overlay, including fractional widths below 1024px.
    panelOverlayFine: '(max-width: 1023.98px)',
    // Desktop layout.
    desktop: '(min-width: 1024px)'
  };
})();
