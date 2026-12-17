import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { UserManagementPanel } from '../../../components/admin/users/UserManagementPanel';
import { UserService } from '../../../services/userService';

vi.mock('../../../hooks/useAuth', () => ({
  useIsAdmin: () => true,
  useAuth: () => ({
    user: { id: 'admin-1', email: 'admin@kitabim.ai', displayName: 'Admin', role: 'admin' },
  }),
}));

vi.mock('../../../i18n/I18nContext', () => ({
  useI18n: () => ({
    t: (key: string, params?: Record<string, unknown>) => {
      if (key === 'admin.users.provider') return 'Provider';
      if (key === 'admin.users.total') return `Total ${params?.count ?? 0}`;
      return key;
    },
  }),
}));

describe('UserManagementPanel provider column', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    class FakeIntersectionObserver {
      observe() {}
      disconnect() {}
      unobserve() {}
    }
    (globalThis as any).IntersectionObserver = FakeIntersectionObserver;
  });

  it('renders Provider column and Google, Facebook, and Apple provider icons', async () => {
    vi.spyOn(UserService, 'listUsers').mockResolvedValue({
      total: 3,
      page: 1,
      page_size: 20,
      users: [
        {
          id: 'u1',
          email: 'ali@gmail.com',
          display_name: 'Ali',
          role: 'admin',
          provider: 'google',
          is_active: true,
        },
        {
          id: 'u2',
          email: 'adil@facebook.placeholder',
          display_name: 'Adil',
          role: 'reader',
          provider: 'facebook',
          is_active: true,
        },
        {
          id: 'u3',
          email: 'ios@privaterelay.appleid.com',
          display_name: 'Amina',
          role: 'reader',
          provider: 'apple',
          is_active: true,
        },
      ],
    });

    render(<UserManagementPanel />);

    await waitFor(() => {
      expect(screen.getByText('Ali')).toBeTruthy();
    });

    expect(screen.getByRole('columnheader', { name: 'Provider' })).toBeTruthy();
    expect(screen.getAllByRole('img', { name: 'Google' }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole('img', { name: 'Facebook' }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole('img', { name: 'Apple' }).length).toBeGreaterThanOrEqual(1);
  });
});
