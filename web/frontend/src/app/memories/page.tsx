import { Metadata } from 'next';
import './styles.css';
import { redirect } from 'next/navigation';

export const metadata: Metadata = {
  title: 'Community Memories',
  description:
    'Relive the moments that matter, discover new stories, and connect with others through our shared community memories.',
};

export default function MemoriesPage() {
  redirect('/dreamforce');
}
