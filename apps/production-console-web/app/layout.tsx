import type { Metadata } from 'next';
import { Noto_Sans_Thai } from 'next/font/google';
import './globals.css';

const thai = Noto_Sans_Thai({ subsets: ['thai', 'latin'], variable: '--font-thai', display: 'swap' });

export const metadata: Metadata = {
  title: 'Production Console · Solo Empire',
  description: 'คลังไฟล์งานผลิต ที่มาของไฟล์ การส่งต่อข้ามเครื่องมือ การตรวจงาน และแพ็กเกจส่งมอบ',
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="th" className={thai.variable}>
      <body>
        <a className="skip-link" href="#main">ข้ามไปยังเนื้อหาหลัก</a>
        {children}
      </body>
    </html>
  );
}
