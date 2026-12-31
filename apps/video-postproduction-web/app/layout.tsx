import type {Metadata} from "next";
import { thai, preloadFonts } from "./fonts";
import type {PropsWithChildren} from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "Post-production studio",
  description: "Local-first AI video post-production control surface",
};

export default function RootLayout({children}: PropsWithChildren) {
  preloadFonts(thai);
  return (
    <html className={thai.variable} lang="th">
      <body>
        <a className="skip-link" href="#main">ข้ามไปยังเนื้อหาหลัก</a>
        <main id="main" className="app-shell">{children}</main>
      </body>
    </html>
  );
}
