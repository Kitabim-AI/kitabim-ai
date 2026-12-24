import { Check, Edit2, Filter, Loader2, Save, Search, Users, X } from 'lucide-react';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth, useIsAdmin } from '../../../hooks/useAuth';
import { useI18n } from '../../../i18n/I18nContext';
import { UserPublic, UserService } from '../../../services/userService';
import { UserAvatar } from '../../common/UserAvatar';


interface UserRowProps {
  user: UserPublic;
  isEditing: boolean;
  editData: { role: 'admin' | 'editor' | 'reader'; isActive: boolean } | null;
  onEdit: () => void;
  onSave: () => void;
  onCancel: () => void;
  onRoleChange: (role: 'admin' | 'editor' | 'reader') => void;
  onStatusChange: (isActive: boolean) => void;
  isSaving: boolean;
  isOwnRecord: boolean;
}

const ProviderBadge: React.FC<{ provider?: string | null; size?: 'sm' | 'md'; unknownLabel: string }> = ({
  provider,
  size = 'md',
  unknownLabel,
}) => {
  const normalized = (provider || '').trim().toLowerCase();
  const boxClass = size === 'sm' ? 'w-5 h-5 rounded-md' : 'w-8 h-8 rounded-xl';
  const iconPx = size === 'sm' ? 12 : 16;

  if (normalized === 'google') {
    return (
      <span
        role="img"
        aria-label="Google"
        title="Google"
        className={`inline-flex items-center justify-center ${boxClass} bg-white dark:bg-slate-800 border border-slate-200/80 dark:border-slate-700 shadow-sm shrink-0`}
      >
        <svg width={iconPx} height={iconPx} viewBox="0 0 18 18" aria-hidden="true">
          <path fill="#4285F4" d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844c-.209 1.125-.843 2.078-1.796 2.717v2.258h2.908c1.702-1.567 2.684-3.874 2.684-6.615z" />
          <path fill="#34A853" d="M9 18c2.43 0 4.467-.806 5.956-2.18l-2.908-2.259c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A8.997 8.997 0 009 18z" />
          <path fill="#FBBC05" d="M3.964 10.71A5.41 5.41 0 013.682 9c0-.593.102-1.17.282-1.71V4.958H.957A8.996 8.996 0 000 9c0 1.452.348 2.827.957 4.042l3.007-2.332z" />
          <path fill="#EA4335" d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0A8.997 8.997 0 00.957 4.958L3.964 7.29C4.672 5.163 6.656 3.58 9 3.58z" />
        </svg>
      </span>
    );
  }

  if (normalized === 'facebook') {
    return (
      <span
        role="img"
        aria-label="Facebook"
        title="Facebook"
        className={`inline-flex items-center justify-center ${boxClass} bg-[#1877F2] text-white shadow-sm shrink-0`}
      >
        <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M24 12.073c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.99 4.388 10.954 10.125 11.854v-8.385H7.078v-3.47h3.047V9.43c0-3.007 1.792-4.669 4.533-4.669 1.312 0 2.686.235 2.686.235v2.953H15.83c-1.491 0-1.956.925-1.956 1.874v2.25h3.328l-.532 3.47h-2.796v8.385C19.612 23.027 24 18.062 24 12.073z" />
        </svg>
      </span>
    );
  }

  if (normalized === 'apple') {
    return (
      <span
        role="img"
        aria-label="Apple"
        title="Apple"
        className={`inline-flex items-center justify-center ${boxClass} bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 shadow-sm shrink-0`}
      >
        <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M17.05 20.28c-.98.95-2.05.8-3.08.35-1.09-.46-2.09-.48-3.24 0-1.44.62-2.2.44-3.06-.35C2.79 15.25 3.51 7.59 9.05 7.31c1.35.07 2.29.74 3.08.8 1.18-.24 2.31-.93 3.57-.84 1.51.12 2.65.72 3.4 1.8-3.12 1.87-2.38 5.98.48 7.13-.57 1.5-1.31 2.99-2.54 4.09zM12.03 7.25c-.15-2.23 1.66-4.07 3.74-4.25.29 2.58-2.34 4.5-3.74 4.25z" />
        </svg>
      </span>
    );
  }

  if (normalized === 'twitter' || normalized === 'x') {
    return (
      <span
        role="img"
        aria-label="X (Twitter)"
        title="X (Twitter)"
        className={`inline-flex items-center justify-center ${boxClass} bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 shadow-sm shrink-0`}
      >
        <svg width={iconPx - 2} height={iconPx - 2} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
        </svg>
      </span>
    );
  }

  if (normalized === 'instagram') {
    return (
      <span
        role="img"
        aria-label="Instagram"
        title="Instagram"
        className={`inline-flex items-center justify-center ${boxClass} bg-gradient-to-tr from-[#f9ce34] via-[#ee2a7b] to-[#6228d7] text-white shadow-sm shrink-0`}
      >
        <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
          <rect x="2" y="2" width="20" height="20" rx="5" ry="5" />
          <circle cx="12" cy="12" r="4" />
          <circle cx="17.5" cy="6.5" r="1" fill="currentColor" stroke="none" />
        </svg>
      </span>
    );
  }

  return (
    <span
      role="img"
      aria-label={provider || unknownLabel}
      title={provider || unknownLabel}
      className={`inline-flex items-center justify-center ${boxClass} bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500 text-[11px] font-medium uppercase shrink-0`}
    >
      {normalized ? normalized.slice(0, 2) : '—'}
    </span>
  );
};

const UserRow: React.FC<UserRowProps> = ({
  user,
  isEditing,
  editData,
  onEdit,
  onSave,
  onCancel,
  onRoleChange,
  onStatusChange,
  isSaving,
  isOwnRecord
}) => {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const [showRoleDropdown, setShowRoleDropdown] = useState(false);
  const [showStatusDropdown, setShowStatusDropdown] = useState(false);

  const roleColors: Record<string, { bg: string; text: string; label: string }> = {
    admin: { bg: 'bg-red-500/5 dark:bg-red-400/5', text: 'text-red-500 dark:text-red-400', label: t('admin.users.admin') },
    editor: { bg: 'bg-blue-500/5 dark:bg-blue-400/5', text: 'text-blue-500 dark:text-blue-400', label: t('admin.users.editor') },
    reader: { bg: 'bg-emerald-500/5 dark:bg-emerald-400/5', text: 'text-emerald-500 dark:text-emerald-400', label: t('admin.users.reader') },
  };

  const statusColors: Record<string, { bg: string; text: string; label: string }> = {
    active: { bg: 'bg-emerald-500/5 dark:bg-emerald-400/5', text: 'text-emerald-500 dark:text-emerald-400', label: t('admin.users.active') },
    inactive: { bg: 'bg-red-500/5 dark:bg-red-400/5', text: 'text-red-500 dark:text-red-400', label: t('admin.users.suspended') },
  };

  const formatDate = (dateString?: string, includeTime: boolean = false) => {
    if (!dateString) return t('admin.users.unknown');
    const date = new Date(dateString);
    if (includeTime) {
      return `${date.toLocaleDateString()} ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
    }
    return date.toLocaleDateString();
  };

  const currentRole = isEditing && editData ? editData.role : user.role;
  const currentStatus = isEditing && editData ? editData.isActive : user.is_active;

  return (
    <tr className={`border-b border-[#0369a1]/5 dark:border-slate-800/30 hover:bg-[#e8f4f8]/20 dark:hover:bg-[#38bdf8]/5 transition-colors group/row ${isEditing ? 'bg-[#0369a1]/5 dark:bg-[#38bdf8]/5' : ''}`}>
      <td className="px-4 md:px-8 py-3 md:py-5">
        <div className="flex items-center gap-2 md:gap-4">
          <UserAvatar
            url={user.avatar_url}
            name={user.display_name}
            className="w-8 h-8 md:w-10 md:h-10 rounded-full object-cover ring-2 ring-[#0369a1]/20"
          />
          <div className="flex flex-col gap-1">
            <div className="font-normal text-[#1a1a1a] dark:text-slate-100 text-[14px] md:text-[16px] lg:text-[18px]">{user.display_name}</div>
            <div className="text-[11px] md:text-[13px] font-normal text-[#94a3b8] dark:text-slate-400 uppercase truncate max-w-[150px] md:max-w-none">{user.email}</div>

            {/* Mobile Provider, Role & Status Section */}
            <div className="flex lg:hidden items-center gap-2 mt-1.5 flex-wrap">
              <ProviderBadge provider={user.provider} size="sm" unknownLabel={t('admin.users.unknown')} />
              <div className="relative">
                {isEditing ? (
                  <button
                    onClick={() => setShowRoleDropdown(!showRoleDropdown)}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 ${roleColors[currentRole]?.bg || 'bg-slate-50'} ${roleColors[currentRole]?.text || 'text-slate-500'} rounded-lg text-[10px] font-normal uppercase border-2 border-[#0369a1] dark:border-[#38bdf8] transition-all active:scale-95 shadow-sm`}
                  >
                    {roleColors[currentRole]?.label || currentRole}
                    <svg width="8" height="8" viewBox="0 0 12 12" fill="currentColor">
                      <path d="M6 8L2 4h8L6 8z" />
                    </svg>
                  </button>
                ) : (
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 ${roleColors[currentRole]?.bg || 'bg-slate-50'} ${roleColors[currentRole]?.text || 'text-slate-500'} rounded-lg text-[9px] font-normal uppercase border border-current/10`}>
                    {roleColors[currentRole]?.label || currentRole}
                  </span>
                )}

                {isEditing && showRoleDropdown && (
                  <div className="absolute top-full start-0 mt-2 w-32 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-1.5 border border-[#0369a1]/10 dark:border-[#38bdf8]/15 rounded-xl" dir={effectiveDir}>
                    {(['admin', 'editor', 'reader'] as const).map((role) => (
                      <button
                        key={role}
                        onClick={() => {
                          setShowRoleDropdown(false);
                          onRoleChange(role);
                        }}
                        className={`w-full flex items-center justify-between px-4 py-2.5 text-[12px] font-normal uppercase transition-all ${role === currentRole ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                      >
                        {roleColors[role].label}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="relative">
                {isEditing ? (
                  <button
                    onClick={() => setShowStatusDropdown(!showStatusDropdown)}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 ${statusColors[currentStatus ? 'active' : 'inactive']?.bg || 'bg-slate-50'} ${statusColors[currentStatus ? 'active' : 'inactive']?.text || 'text-slate-500'} rounded-lg text-[10px] font-normal uppercase border-2 border-[#0369a1] dark:border-[#38bdf8] transition-all active:scale-95 shadow-sm`}
                  >
                    {statusColors[currentStatus ? 'active' : 'inactive']?.label}
                    <svg width="8" height="8" viewBox="0 0 12 12" fill="currentColor">
                      <path d="M6 8L2 4h8L6 8z" />
                    </svg>
                  </button>
                ) : (
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 ${statusColors[currentStatus ? 'active' : 'inactive']?.bg || 'bg-slate-50'} ${statusColors[currentStatus ? 'active' : 'inactive']?.text || 'text-slate-500'} rounded-lg text-[9px] font-normal uppercase border border-current/10`}>
                    {statusColors[currentStatus ? 'active' : 'inactive']?.label}
                  </span>
                )}

                {isEditing && showStatusDropdown && (
                  <div className="absolute top-full start-0 mt-2 w-32 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-1.5 border border-[#0369a1]/10 dark:border-[#38bdf8]/15 rounded-xl" dir={effectiveDir}>
                    {([
                      { value: true, key: 'active' },
                      { value: false, key: 'inactive' }
                    ] as const).map((status) => (
                      <button
                        key={status.key}
                        onClick={() => {
                          setShowStatusDropdown(false);
                          onStatusChange(status.value);
                        }}
                        className={`w-full flex items-center justify-between px-4 py-2.5 text-[12px] font-normal uppercase transition-all ${status.value === currentStatus ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                      >
                        {statusColors[status.key].label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </td>

      <td className="hidden lg:table-cell px-4 md:px-6 py-3 md:py-5 text-center">
        <ProviderBadge provider={user.provider} unknownLabel={t('admin.users.unknown')} />
      </td>

      <td className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5">
        {isEditing ? (
          <div className="relative">
            <button
              onClick={() => setShowRoleDropdown(!showRoleDropdown)}
              className={`inline-flex items-center gap-1 md:gap-2 px-2 md:px-3 py-1 md:py-1.5 ${roleColors[currentRole]?.bg || 'bg-slate-50'} ${roleColors[currentRole]?.text || 'text-slate-500'} rounded-lg text-[11px] md:text-[14px] font-normal uppercase transition-all active:scale-95 border-2 border-[#0369a1] dark:border-[#38bdf8]`}
            >
              {roleColors[currentRole]?.label || currentRole}
              <svg width="8" height="8" viewBox="0 0 12 12" fill="currentColor" className="md:w-[10px] md:h-[10px]">
                <path d="M6 8L2 4h8L6 8z" />
              </svg>
            </button>

            {showRoleDropdown && (
              <div className="absolute top-full left-0 mt-2 w-48 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-2 border border-[#0369a1]/10 dark:border-[#38bdf8]/15" style={{ borderRadius: '16px' }}>
                {(['admin', 'editor', 'reader'] as const).map((role) => (
                  <button
                    key={role}
                    onClick={() => {
                      setShowRoleDropdown(false);
                      onRoleChange(role);
                    }}
                    className={`w-full flex items-center px-5 py-3 text-[14px] font-normal uppercase transition-all ${role === currentRole ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                  >
                    {roleColors[role].label}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <span className={`inline-flex items-center gap-1 md:gap-2 px-2 md:px-3 py-1 md:py-1.5 ${roleColors[currentRole]?.bg || 'bg-slate-50'} ${roleColors[currentRole]?.text || 'text-slate-500'} rounded-lg text-[11px] md:text-[14px] font-normal uppercase border border-current/10`}>
            {roleColors[currentRole]?.label || currentRole}
          </span>
        )}
      </td>

      <td className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5">
        {isEditing ? (
          <div className="relative">
            <button
              onClick={() => setShowStatusDropdown(!showStatusDropdown)}
              className={`inline-flex items-center gap-1 md:gap-2 px-2 md:px-3 py-1 md:py-1.5 ${statusColors[currentStatus ? 'active' : 'inactive']?.bg || 'bg-slate-50'} ${statusColors[currentStatus ? 'active' : 'inactive']?.text || 'text-slate-500'} rounded-lg text-[11px] md:text-[14px] font-normal uppercase transition-all active:scale-95 border-2 border-[#0369a1] dark:border-[#38bdf8]`}
            >
              {statusColors[currentStatus ? 'active' : 'inactive']?.label || (currentStatus ? t('admin.users.active') : t('admin.users.suspended'))}
              <svg width="8" height="8" viewBox="0 0 12 12" fill="currentColor" className="md:w-[10px] md:h-[10px]">
                <path d="M6 8L2 4h8L6 8z" />
              </svg>
            </button>

            {showStatusDropdown && (
              <div className="absolute top-full left-0 mt-2 w-48 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-2 border border-[#0369a1]/10 dark:border-[#38bdf8]/15" style={{ borderRadius: '16px' }}>
                {([
                  { value: true, key: 'active' },
                  { value: false, key: 'inactive' }
                ] as const).map((status) => (
                  <button
                    key={status.key}
                    onClick={() => {
                      setShowStatusDropdown(false);
                      onStatusChange(status.value);
                    }}
                    className={`w-full flex items-center px-5 py-3 text-[14px] font-normal uppercase transition-all ${status.value === currentStatus ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                  >
                    {statusColors[status.key].label}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <span className={`inline-flex items-center gap-1 md:gap-2 px-2 md:px-3 py-1 md:py-1.5 ${statusColors[currentStatus ? 'active' : 'inactive']?.bg || 'bg-slate-50'} ${statusColors[currentStatus ? 'active' : 'inactive']?.text || 'text-slate-500'} rounded-lg text-[11px] md:text-[14px] font-normal uppercase border border-current/10`}>
            {statusColors[currentStatus ? 'active' : 'inactive']?.label || (currentStatus ? t('admin.users.active') : t('admin.users.suspended'))}
          </span>
        )}
      </td>

      <td className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-[13px] md:text-[16px] font-bold text-[#94a3b8] dark:text-slate-400">
        {formatDate(user.created_at)}
      </td>

      <td className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-[13px] md:text-[14px] font-bold text-[#94a3b8] dark:text-slate-400">
        {formatDate(user.last_login_at, true)}
      </td>

      <td className="px-4 md:px-8 py-3 md:py-5 text-left">
        <div className="flex items-center justify-end gap-1 md:gap-2">
          {isEditing ? (
            <>
              <button
                onClick={onSave}
                disabled={isSaving}
                className="p-1.5 md:p-2.5 bg-[#0369a1] text-white rounded-xl hover:bg-[#0369a1]/90 transition-all shadow-lg shadow-[#0369a1]/10 disabled:opacity-50"
                title={t('common.save')}
              >
                {isSaving ? <Loader2 size={16} className="animate-spin md:w-[18px] md:h-[18px]" /> : <Save size={16} className="md:w-[18px] md:h-[18px]" />}
              </button>
              <button
                onClick={onCancel}
                disabled={isSaving}
                className="p-1.5 md:p-2 bg-slate-100 dark:bg-slate-800 text-slate-400 dark:text-slate-500 rounded-xl hover:bg-slate-200 dark:hover:bg-slate-700 active:scale-90 transition-all disabled:opacity-50"
                title={t('common.cancel')}
              >
                <X size={18} className="md:w-5 md:h-5" />
              </button>
            </>
          ) : (
            <button
              onClick={onEdit}
              disabled={isOwnRecord}
              className={`p-1.5 md:p-2 rounded-xl transition-all ${isOwnRecord
                ? 'bg-slate-100 dark:bg-slate-800 text-slate-300 dark:text-slate-650 cursor-not-allowed'
                : 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8] hover:bg-[#0369a1] dark:hover:bg-[#38bdf8] hover:text-white dark:hover:text-slate-950'
                }`}
              title={isOwnRecord ? t('admin.users.cannotEditSelf') : t('common.edit')}
            >
              <Edit2 size={16} className="md:w-[18px] md:h-[18px]" />
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

export function UserManagementPanel() {
  const { t, language, dir } = useI18n();
  const effectiveDir = dir ?? (language === 'en' ? 'ltr' : 'rtl');
  const isAdmin = useIsAdmin();
  const { user: currentUser } = useAuth();
  const [users, setUsers] = useState<UserPublic[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  const [roleFilter, setRoleFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isRoleFilterOpen, setIsRoleFilterOpen] = useState(false);
  const [isStatusFilterOpen, setIsStatusFilterOpen] = useState(false);
  const roleFilterRef = useRef<HTMLDivElement>(null);
  const statusFilterRef = useRef<HTMLDivElement>(null);
  const loaderRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Edit state
  const [editingUserId, setEditingUserId] = useState<string | null>(null);
  const [editData, setEditData] = useState<{ role: 'admin' | 'editor' | 'reader'; isActive: boolean } | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  // Debounce search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 500);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 50);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (roleFilterRef.current && !roleFilterRef.current.contains(event.target as Node)) {
        setIsRoleFilterOpen(false);
      }
      if (statusFilterRef.current && !statusFilterRef.current.contains(event.target as Node)) {
        setIsStatusFilterOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const loadUsers = useCallback(async (isInitial: boolean = false) => {
    if (!isAdmin) return;
    if (!isInitial && (isLoading || isLoadingMore || !hasMore)) return;

    if (isInitial) {
      setIsLoading(true);
      setPage(1);
    } else {
      setIsLoadingMore(true);
    }

    setError(null);
    try {
      const nextPage = isInitial ? 1 : page + 1;
      const data = await UserService.listUsers(nextPage, pageSize, roleFilter, statusFilter, debouncedSearch);

      if (isInitial) {
        setUsers(data.users);
      } else {
        setUsers(prev => {
          const existingIds = prev.map(u => u.id);
          const newUsers = data.users.filter(u => !existingIds.includes(u.id));
          return [...prev, ...newUsers];
        });
        setPage(nextPage);
      }

      setTotal(data.total);
      setHasMore(data.users.length === pageSize && (isInitial ? data.users.length : users.length + data.users.length) < data.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('admin.users.loadError'));
    } finally {
      setIsLoading(false);
      setIsLoadingMore(false);
    }
  }, [isAdmin, page, pageSize, roleFilter, statusFilter, debouncedSearch, isLoading, isLoadingMore, hasMore, users.length]);

  useEffect(() => {
    loadUsers(true);
  }, [isAdmin, roleFilter, statusFilter, debouncedSearch]); // Reload on filter or search change

  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !isLoading && !isLoadingMore && hasMore) {
          loadUsers(false);
        }
      },
      { threshold: 0.1, rootMargin: '1200px' }
    );

    if (loaderRef.current) observer.observe(loaderRef.current);
    return () => observer.disconnect();
  }, [loadUsers, isLoading, isLoadingMore, hasMore]);

  const handleEdit = (user: UserPublic) => {
    setEditingUserId(user.id);
    setEditData({
      role: user.role,
      isActive: user.is_active
    });
  };

  const handleSave = async (userId: string) => {
    if (!editData) return;

    setIsSaving(true);
    try {
      const user = users.find(u => u.id === userId);
      if (!user) return;

      // Update role if changed
      if (editData.role !== user.role) {
        const updatedUser = await UserService.changeUserRole(userId, editData.role);
        setUsers(prev => prev.map(u => u.id === userId ? { ...u, role: updatedUser.role } : u));
      }

      // Update status if changed
      if (editData.isActive !== user.is_active) {
        const updatedUser = await UserService.changeUserStatus(userId, editData.isActive);
        setUsers(prev => prev.map(u => u.id === userId ? { ...u, is_active: updatedUser.is_active } : u));
      }

      setEditingUserId(null);
      setEditData(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('admin.users.statusUpdateError'));
    } finally {
      setIsSaving(false);
    }
  };

  const handleCancel = () => {
    setEditingUserId(null);
    setEditData(null);
  };

  if (!isAdmin) {
    return (
      <div className="glass-panel dark:bg-slate-900/60 border border-[#0369a1]/10 dark:border-slate-800 p-20 flex flex-col items-center justify-center text-center shadow-xl rounded-[24px]">
        <div className="p-4 bg-red-50 dark:bg-red-950/20 text-red-500 rounded-3xl mb-6">
          <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
            <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
            <path d="M7 11V7a5 5 0 0110 0v4" />
          </svg>
        </div>
        <h3 className="text-xl font-normal text-[#1a1a1a] dark:text-slate-100 mb-2">{t('admin.users.accessRequired')}</h3>
        <p className="text-[#94a3b8] dark:text-slate-400 font-normal">{t('admin.users.accessRequiredDetail')}</p>
      </div>
    );
  }

  return (
    <div className="space-y-6 md:space-y-8 animate-fade-in" dir={effectiveDir} lang={language}>


      {/* Search and Filters Bar */}
      <div className="flex flex-col-reverse md:flex-row gap-3 md:gap-4">
        <div className="relative flex-1 lg:flex-none lg:w-[30%] group" dir="ltr">
          <div className="absolute inset-y-0 left-4 flex items-center pointer-events-none text-[#0369a1] dark:text-[#38bdf8] transition-colors">
            <Search size={18} strokeWidth={3} />
          </div>
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            ref={inputRef}
            placeholder={t('admin.users.searchPlaceholder') || "ئابونتلارنى ئىزدەش (نامى ياكى ئېلخەت)..."}
            dir="ltr"
            lang="en"
            className="w-full pl-12 pr-12 py-2.5 md:py-3 bg-white dark:bg-slate-900 border-2 border-[#0369a1]/10 dark:border-[#38bdf8]/10 rounded-2xl text-[#1a1a1a] dark:text-slate-100 placeholder:text-slate-400 dark:placeholder:text-slate-500 outline-none focus:border-[#0369a1] dark:focus:border-[#38bdf8] transition-all shadow-sm text-base text-left"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery('')}
              className="absolute inset-y-0 right-4 flex items-center text-[#94a3b8] hover:text-[#0369a1] dark:hover:text-[#38bdf8] transition-colors active:scale-95"
            >
              <X size={16} strokeWidth={3} />
            </button>
          )}
        </div>

        <div className="flex items-center gap-2 text-[12px] md:text-[14px] font-normal text-[#0369a1] dark:text-[#38bdf8] bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 px-3 md:px-4 py-2 md:py-2.5 rounded-full border border-[#0369a1]/20 dark:border-[#38bdf8]/20 shadow-sm whitespace-nowrap self-end md:self-auto md:mr-auto">
          <Users size={12} className="md:w-[14px] md:h-[14px]" />
          {t('admin.users.total', { count: total })}
        </div>
      </div>

      {/* Error */}
      {error && (
        <div className="px-8 py-4 bg-red-50 border border-red-100 rounded-2xl flex items-center justify-between">
          <div className="flex items-center gap-3 text-red-600 text-sm font-normal">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
              <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z" />
            </svg>
            {error}
          </div>
          <button onClick={() => setError(null)} className="text-red-400 hover:text-red-600 transition-colors">✕</button>
        </div>
      )}

      <div className="glass-panel dark:bg-slate-900/60 shadow-xl border border-[#0369a1]/10 dark:border-slate-800 rounded-[16px] md:rounded-[24px]" style={{ padding: 0, overflow: 'visible' }}>
        <div className="overflow-x-auto rounded-[16px] md:rounded-[24px]" style={{ overflow: 'hidden' }}>
          <table className="w-full text-start lg:min-w-[700px]" dir={effectiveDir}>
            <thead>
              <tr className="bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 text-[12px] md:text-[14px] lg:text-[16px] font-normal text-[#0369a1] dark:text-[#38bdf8] uppercase border-b border-[#0369a1]/10 dark:border-slate-800">
                <th scope="col" className="px-4 md:px-8 py-3 md:py-5 text-start font-normal">{t('admin.users.user')}</th>
                <th scope="col" className="hidden lg:table-cell px-4 md:px-6 py-3 md:py-5 text-center font-normal">{t('admin.users.provider')}</th>
                <th scope="col" className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-start font-normal">
                  <div className="flex items-center gap-1 md:gap-2 relative">
                    {t('admin.users.role')}
                    <button
                      onClick={() => setIsRoleFilterOpen(!isRoleFilterOpen)}
                      className={`p-1.5 rounded-lg transition-all ${roleFilter !== 'all' ? 'bg-[#0369a1] text-white shadow-md' : 'hover:bg-[#0369a1]/10'}`}
                    >
                      <Filter size={14} strokeWidth={roleFilter !== 'all' ? 3 : 2} />
                    </button>

                    {isRoleFilterOpen && (
                      <div
                        ref={roleFilterRef}
                        className="absolute top-full left-0 mt-2 w-48 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-2 border border-[#0369a1]/10 dark:border-[#38bdf8]/15"
                        style={{ borderRadius: '16px' }}
                      >
                        {[
                          { id: 'all', label: t('admin.users.allRoles') },
                          { id: 'admin', label: t('admin.users.admins') },
                          { id: 'editor', label: t('admin.users.editors') },
                          { id: 'reader', label: t('admin.users.readers') }
                        ].map((role) => (
                          <button
                            key={role.id}
                            onClick={() => {
                              setRoleFilter(role.id);
                              setIsRoleFilterOpen(false);
                            }}
                            className={`w-full flex items-center justify-between px-5 py-3 text-[14px] font-normal uppercase transition-all ${roleFilter === role.id ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                          >
                            {role.label}
                            {roleFilter === role.id && <Check size={14} strokeWidth={3} />}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </th>
                <th scope="col" className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-start font-normal">
                  <div className="flex items-center gap-1 md:gap-2 relative">
                    {t('admin.users.status')}
                    <button
                      onClick={() => setIsStatusFilterOpen(!isStatusFilterOpen)}
                      className={`p-1.5 rounded-lg transition-all ${statusFilter !== 'all' ? 'bg-[#0369a1] text-white shadow-md' : 'hover:bg-[#0369a1]/10'}`}
                    >
                      <Filter size={14} strokeWidth={statusFilter !== 'all' ? 3 : 2} />
                    </button>

                    {isStatusFilterOpen && (
                      <div
                        ref={statusFilterRef}
                        className="absolute top-full left-0 mt-2 w-48 bg-white/95 dark:bg-slate-900/95 backdrop-blur-xl glass-panel shadow-2xl z-[100] overflow-hidden py-2 border border-[#0369a1]/10 dark:border-[#38bdf8]/15"
                        style={{ borderRadius: '16px' }}
                      >
                        {[
                          { id: 'all', label: t('admin.users.allStatuses') },
                          { id: 'active', label: t('admin.users.active') },
                          { id: 'inactive', label: t('admin.users.suspended') }
                        ].map((status) => (
                          <button
                            key={status.id}
                            onClick={() => {
                              setStatusFilter(status.id);
                              setIsStatusFilterOpen(false);
                            }}
                            className={`w-full flex items-center justify-between px-5 py-3 text-[14px] font-normal uppercase transition-all ${statusFilter === status.id ? 'bg-[#0369a1]/10 dark:bg-[#38bdf8]/10 text-[#0369a1] dark:text-[#38bdf8]' : 'text-[#1a1a1a] dark:text-slate-200 hover:bg-[#0369a1]/5 dark:hover:bg-[#38bdf8]/10'}`}
                          >
                            {status.label}
                            {statusFilter === status.id && <Check size={14} strokeWidth={3} />}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </th>
                <th scope="col" className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-start font-normal">{t('admin.users.joinedDate')}</th>
                <th scope="col" className="hidden lg:table-cell px-4 md:px-8 py-3 md:py-5 text-start font-normal">{t('admin.users.lastLogin')}</th>
                <th scope="col" className="px-4 md:px-8 py-3 md:py-5 text-left font-normal">{t('admin.table.actions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#0369a1]/5 dark:divide-slate-800/30">
              {isLoading && users.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-20 text-center">
                    <div className="w-10 h-10 border-4 border-[#0369a1]/5 dark:border-[#38bdf8]/5 border-t-[#0369a1] dark:border-t-[#38bdf8] rounded-full animate-spin mx-auto text-[#0369a1] dark:text-[#38bdf8]"></div>
                  </td>
                </tr>
              ) : users.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-20 text-center font-bold text-[#94a3b8] dark:text-slate-500">{t('admin.users.notFound')}</td>
                </tr>
              ) : (
                users.map((user) => (
                  <UserRow
                    key={user.id}
                    user={user}
                    isEditing={editingUserId === user.id}
                    editData={editingUserId === user.id ? editData : null}
                    onEdit={() => handleEdit(user)}
                    onSave={() => handleSave(user.id)}
                    onCancel={handleCancel}
                    onRoleChange={(role) => setEditData(prev => prev ? { ...prev, role } : null)}
                    onStatusChange={(isActive) => setEditData(prev => prev ? { ...prev, isActive } : null)}
                    isSaving={isSaving}
                    isOwnRecord={currentUser?.id === user.id}
                  />
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Infinite Scroll Trigger */}
        <div ref={loaderRef} className="px-8 py-8 border-t border-[#0369a1]/10 dark:border-slate-800/50 flex flex-col items-center justify-center bg-[#0369a1]/5 dark:bg-[#38bdf8]/5 gap-4">
          {isLoadingMore && !isLoading ? (
            <div className="flex flex-col items-center gap-3 animate-fade-in">
              <div className="w-8 h-8 border-3 border-[#0369a1]/10 dark:border-[#38bdf8]/10 border-t-[#0369a1] dark:border-t-[#38bdf8] rounded-full animate-spin"></div>
              <span className="text-[10px] font-black text-[#0369a1] dark:text-[#38bdf8] uppercase animate-pulse">{t('common.loadingMore')}</span>
            </div>
          ) : !hasMore && users.length > 0 && (
            <div className="flex flex-col items-center gap-3 opacity-30">
              <div className="w-12 h-[1px] bg-[#94a3b8] dark:bg-slate-700" />
              <p className="text-[10px] font-black text-[#94a3b8] dark:text-slate-400 uppercase">{t('common.endOfList')}</p>
              <div className="w-12 h-[2px] bg-[#94a3b8] dark:bg-slate-700" />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default UserManagementPanel;
