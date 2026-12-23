import type { Metadata } from 'next';
import './globals.css';
export const metadata: Metadata = { title: 'BuildPAT — Your construction companion', description: 'Independent construction intelligence for building owners.' };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="en"><body>{children}</body></html>; }
