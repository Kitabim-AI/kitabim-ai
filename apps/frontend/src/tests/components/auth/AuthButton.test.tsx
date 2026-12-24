import { OAuthButtonGroup, UserMenu } from '@/src/components/auth/AuthButton';
import * as AppContextModule from '@/src/context/AppContext';
import { renderWithProviders as render } from '@/src/tests/test-utils';
import { fireEvent, screen } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

vi.mock('@/src/hooks/useAuth', async () => {
  const actual = await vi.importActual('@/src/hooks/useAuth');
  return {
    ...(actual as any),
    useAuth: vi.fn(() => ({
      user: { displayName: 'Test User', email: 't@example.com', avatarUrl: null, role: 'reader' },
      logout: vi.fn(),
      isLoading: false,
    })),
  };
});

vi.mock('@/src/context/AppContext', async () => {
  const actual = await vi.importActual('@/src/context/AppContext');
  return {
    ...actual as any,
    useAppContext: vi.fn(),
  };
});

const renderMenu = () => {
  const setView = vi.fn();
  const setActiveTab = vi.fn();
  vi.mocked(AppContextModule.useAppContext).mockReturnValue({ setView, setActiveTab } as any);
  render(<UserMenu />);
  return { setView, setActiveTab };
};

beforeEach(() => vi.clearAllMocks());

test('shows Bookmarks shortcut for signed-in users', () => {
  renderMenu();
  fireEvent.click(screen.getByRole('button'));

  expect(screen.queryByText('nav.continueReading')).not.toBeInTheDocument();
  expect(screen.getByText('nav.bookmarks')).toBeInTheDocument();
});

test('Bookmarks shortcut navigates to the Library bookmarks tab', () => {
  const { setView, setActiveTab } = renderMenu();
  fireEvent.click(screen.getByRole('button'));
  fireEvent.click(screen.getByText('nav.bookmarks'));

  expect(setView).toHaveBeenCalledWith('library');
  expect(setActiveTab).toHaveBeenCalledWith('bookmarks');
});

test('OAuthButtonGroup renders options in normal flow when inline is true', () => {
  render(<OAuthButtonGroup inline />);
  fireEvent.click(screen.getByRole('button'));

  const googleButton = screen.getByText(/Google/i).closest('button');
  expect(googleButton).toBeInTheDocument();
  expect(googleButton?.parentElement).not.toHaveClass('absolute');
  expect(googleButton?.parentElement).toHaveClass('w-full');
});

test('UserMenu dropdown aligns to inline-end so it stays in viewport in LTR and RTL', () => {
  renderMenu();
  fireEvent.click(screen.getByRole('button'));

  const dropdown = screen.getByText('nav.bookmarks').closest('div.absolute');
  expect(dropdown).toHaveClass('end-0');
  expect(dropdown).not.toHaveClass('left-0');
});

test('OAuthButtonGroup dropdown aligns to inline-end by default and inline-start when side="right"', () => {
  const { rerender } = render(<OAuthButtonGroup />);
  fireEvent.click(screen.getByRole('button'));
  let dropdown = screen.getByText(/Google/i).closest('button')?.parentElement;
  expect(dropdown).toHaveClass('end-0');
  expect(dropdown).not.toHaveClass('left-0');

  rerender(<OAuthButtonGroup side="right" />);
  dropdown = screen.getByText(/Google/i).closest('button')?.parentElement;
  expect(dropdown).toHaveClass('start-0');
  expect(dropdown).not.toHaveClass('right-0');
});
