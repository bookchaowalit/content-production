import { preload } from "react-dom";
import "./fonts.css";

// The font files are in public/fonts, their CSS in fonts.css. The class sets the --font-* variable.
export const thai = {
  variable: "ff-thai",
  preload: [
    "/fonts/noto-sans-thai-latin.65739977.woff2",
    "/fonts/noto-sans-thai-thai.0558c764.woff2",
  ],
};

/** Asks for the main files before the CSS is read. Call it in the layout with the fonts the page uses. */
export function preloadFonts(...fonts: { readonly preload: readonly string[] }[]) {
  for (const href of fonts.flatMap((font) => font.preload)) {
    preload(href, { as: "font", type: "font/woff2", crossOrigin: "anonymous" });
  }
}
