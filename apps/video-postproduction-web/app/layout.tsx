import type {Metadata} from "next";
import {Noto_Sans_Thai} from "next/font/google";
import type {PropsWithChildren} from "react";

import "./globals.css";

const thai = Noto_Sans_Thai({subsets: ["thai", "latin"], variable: "--font-thai", display: "swap"});

export const metadata: Metadata = {
  title: "Post-production studio",
  description: "Local-first AI video post-production control surface",
};

export default function RootLayout({children}: PropsWithChildren) {
  return (
    <html className={thai.variable} lang="th">
      <body>
        <a className="skip-link" href="#main">ข้ามไปยังเนื้อหาหลัก</a>
        <main id="main" className="app-shell">{children}</main>
      </body>
    </html>
  );
}
