import type { Metadata } from 'next';
import { thai, preloadFonts } from './fonts';
import './globals.css';

export const metadata: Metadata = {
  title: 'Production Console · Solo Empire',
  description: 'คลังไฟล์งานผลิต ที่มาของไฟล์ การส่งต่อข้ามเครื่องมือ การตรวจงาน และแพ็กเกจส่งมอบ',
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  preloadFonts(thai);
  return (
    <html lang="th" className={thai.variable}>
      <body>
        <a className="skip-link" href="#main">ข้ามไปยังเนื้อหาหลัก</a>
        {children}
      </body>
    </html>
  );
}
