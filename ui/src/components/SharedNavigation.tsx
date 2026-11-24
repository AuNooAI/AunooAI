/**
 * Shared Navigation - Used across all pages
 * Comprehensive menu matching Figma design
 */

import { useState, useEffect } from 'react';
import { useTheme } from 'next-themes';
import {
  Home, Search, Settings, Info, Moon,
  ChevronDown, User, LogOut, TrendingUp, BarChart3, Scale,
  Wand2, Clock, Download, Sliders, Sparkles, FolderPlus,
  Brain, BarChart, Edit, Database as DatabaseIcon, Heart,
  Book, MessageSquare, Chrome, Compass
} from 'lucide-react';
import { useModules } from '../hooks/useModules';
import { AunooLogo } from './AunooLogo';

interface SharedNavigationProps {
  currentPage: 'health' | 'anticipate' | 'investigate' | 'gather';
  onTopicEditorClick?: () => void;
  /** Dedicated Brand Watcher tenant override; when omitted the component
   * determines it itself via /api/modules (session-cached). */
  dedicatedMode?: boolean | null;
}

interface UserInfo {
  username: string;
  email: string;
}

export function SharedNavigation({ currentPage, onTopicEditorClick, dedicatedMode }: SharedNavigationProps) {
  const [expandedSections, setExpandedSections] = useState<{[key: string]: boolean}>({});
  const [userInfo, setUserInfo] = useState<UserInfo>({ username: 'User', email: 'user@example.com' });
  const { theme, setTheme } = useTheme();
  const isDark = theme === 'dark';
  const { dedicatedMode: fetchedDedicated } = useModules();
  // null = unknown (first paint before /api/modules resolves): keep the
  // dedicated-only items hidden rather than flashing the full menu.
  const dedicated = dedicatedMode ?? fetchedDedicated;
  const fullNav = dedicated === false;

  useEffect(() => {
    // Fetch user info from API
    fetch('/api/users/me')
      .then(res => res.json())
      .then(data => {
        setUserInfo({
          username: data.username || 'User',
          email: data.email || 'user@example.com'
        });
      })
      .catch(err => {
        console.error('Failed to fetch user info:', err);
      });
  }, []);

  const toggleSection = (section: string) => {
    setExpandedSections(prev => ({
      ...prev,
      [section]: !prev[section]
    }));
  };

  const subItem = (href: string, Icon: typeof Sliders, label: string) => (
    <li>
      <a href={href} className="aunoo-nav__item aunoo-nav__item--sub">
        <Icon className="aunoo-nav__icon" />
        <span className="aunoo-nav__text">{label}</span>
      </a>
    </li>
  );

  const externalItem = (href: string, Icon: typeof Book, label: string) => (
    <li>
      <a href={href} target="_blank" rel="noopener noreferrer" className="aunoo-nav__item aunoo-nav__item--sub">
        <Icon className="aunoo-nav__icon" />
        <span className="aunoo-nav__text">{label}</span>
      </a>
    </li>
  );

  const mainItem = (page: SharedNavigationProps['currentPage'], href: string, Icon: typeof Home, label: string) => (
    <li>
      <a href={href} className="aunoo-nav__item" aria-current={currentPage === page ? 'page' : undefined}>
        <Icon className="aunoo-nav__icon" />
        <span className="aunoo-nav__text">{label}</span>
      </a>
    </li>
  );

  const disclosure = (key: string, Icon: typeof Settings, label: string) => (
    <button
      type="button"
      onClick={() => toggleSection(key)}
      className="aunoo-nav__item"
      aria-expanded={!!expandedSections[key]}
    >
      <Icon className="aunoo-nav__icon" />
      <span className="aunoo-nav__text">{label}</span>
      <ChevronDown className="aunoo-nav__chevron" />
    </button>
  );

  // Sidebar styling: styles/aunoo-shell.css (aunoo design system)
  return (
    <nav className="aunoo-nav" aria-label="Main">
      <div className="aunoo-nav__brand">
        <AunooLogo />
        {dedicated === true && <div className="aunoo-nav__brand-sub">Brand Watcher</div>}
      </div>

      <div className="aunoo-nav__groups">
        <div>
          <div className="aunoo-nav__label">General</div>
          <ul className="aunoo-nav__list">
            {fullNav && mainItem('health', '/', Home, 'Operations HQ')}
            {fullNav && mainItem('anticipate', '/trend-convergence', TrendingUp, 'Anticipate')}
            {mainItem('investigate', '/explore', Search, dedicated === true ? 'Brand Watcher' : 'Explore')}
            {fullNav && mainItem('gather', '/gather', Download, 'Gather')}
          </ul>
        </div>

        <div>
          <div className="aunoo-nav__label">Support</div>
          <ul className="aunoo-nav__list">
            <li>
              {disclosure('settings', Settings, 'Settings')}
              {expandedSections.settings && (
                <ul className="aunoo-nav__list aunoo-nav__sublist">
                  {subItem('/config', Sliders, 'App Configuration')}
                  {fullNav && (<>
                    {subItem('/trend-convergence?onboarding=true', Sparkles, 'AI-guided Topic Setup')}
                    {onTopicEditorClick ? (
                      <li>
                        <button type="button" onClick={onTopicEditorClick} className="aunoo-nav__item aunoo-nav__item--sub">
                          <FolderPlus className="aunoo-nav__icon" />
                          <span className="aunoo-nav__text">Topic Editor</span>
                        </button>
                      </li>
                    ) : subItem('/create_topic', FolderPlus, 'Topic Editor')}
                    {subItem('/promptmanager', Brain, 'Prompt Engineering')}
                    {subItem('/model-bias-arena', Scale, 'Model Bias Arena')}
                    {subItem('/vector-analysis-improved', BarChart, 'Exploratory Analysis')}
                    {subItem('/database-editor', Edit, 'Database Editor')}
                    {subItem('/analytics', DatabaseIcon, 'Analytics')}
                  </>)}
                </ul>
              )}
            </li>

            <li>
              {disclosure('appInfo', Info, 'App Info')}
              {expandedSections.appInfo && (
                <ul className="aunoo-nav__list aunoo-nav__sublist">
                  {externalItem('https://aunoo-ai.gitbook.io/aunoo-ai-kb', Book, 'Knowledge Base')}
                  {externalItem('https://discord.gg/hEUNYDm5KH', MessageSquare, 'Discord Community')}
                  {externalItem('https://chromewebstore.google.com/detail/aunoo-ai-chrome-browser-e/fjgiomiceklnoaefnhliablhgoodceji', Chrome, 'Chrome Extension')}
                </ul>
              )}
            </li>

            <li>
              <button
                type="button"
                className="aunoo-nav__item"
                role="switch"
                aria-checked={isDark}
                onClick={() => setTheme(isDark ? 'light' : 'dark')}
              >
                <Moon className="aunoo-nav__icon" />
                <span className="aunoo-nav__text">Dark Mode</span>
                <span className="aunoo-nav__switch" data-on={isDark} aria-hidden="true" />
              </button>
            </li>
          </ul>
        </div>
      </div>

      <div className="aunoo-nav__footer">
        <div className="aunoo-nav__avatar" aria-hidden="true">
          {userInfo.username ? userInfo.username.charAt(0) : <User className="aunoo-nav__icon" />}
        </div>
        <div className="aunoo-nav__user">
          <div className="aunoo-nav__user-name">{userInfo.username}</div>
          <div className="aunoo-nav__user-email">{userInfo.email}</div>
        </div>
        <a href="/logout" className="aunoo-nav__logout" aria-label="Log out" title="Log out">
          <LogOut />
        </a>
      </div>
    </nav>
  );
}
