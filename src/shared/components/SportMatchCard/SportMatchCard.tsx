import { useEffect, useState } from 'react';
import { BarChart2, Bookmark, Play } from 'lucide-react';
import type { ISportMatch } from '@/shared/types/scena.types';
import styles from './SportMatchCard.module.css';

interface ISportMatchCardProps {
  match: ISportMatch;
  isBookmarked?: boolean;
  onWatch: () => void;
  onDetails?: () => void;
  onToggleBookmark?: () => void;
}

function getInitials(name: string): string {
  const words = name
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return 'VS';
  if (words.length === 1) return words[0].slice(0, 3).toUpperCase();
  return words
    .slice(0, 3)
    .map((w) => w[0])
    .join('')
    .toUpperCase();
}

export function SportTeamCrest({
  logoUrl,
  name,
  size = 26,
}: {
  logoUrl?: string;
  name: string;
  size?: number;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [logoUrl]);

  if (logoUrl && !failed) {
    return (
      <img
        className={styles.teamLogo}
        style={{ width: size, height: size }}
        src={logoUrl}
        alt={name}
        loading="lazy"
        decoding="async"
        onError={() => setFailed(true)}
      />
    );
  }

  return (
    <span
      className={styles.teamCrestFallback}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      {getInitials(name)}
    </span>
  );
}

export function SportFlagImg({
  flagUrl,
  alt = '',
  compact = false,
}: {
  flagUrl?: string;
  alt?: string;
  compact?: boolean;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [flagUrl]);

  if (!flagUrl || failed) return null;
  return (
    <img
      className={compact ? styles.teamFlag : styles.countryFlag}
      src={flagUrl}
      alt={alt}
      title={alt || undefined}
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  );
}

export function SportMatchCard({
  match,
  isBookmarked = false,
  onWatch,
  onDetails,
  onToggleBookmark,
}: ISportMatchCardProps) {
  const hasTeams = Boolean(match.home_name && match.away_name);
  const showDistinctLeagueLogo = Boolean(match.league_logo && match.league_logo !== match.country_flag);
  const badgeText = match.is_live
    ? `LIVE${match.minute_str ? ` · ${match.minute_str}` : ''}`
    : match.is_finished
      ? 'Terminata'
      : match.date_str || match.time_str;

  return (
    <article className={styles.card}>
      <div className={styles.topRow}>
        <div className={styles.leagueRow}>
          <SportFlagImg flagUrl={match.country_flag} alt={match.country_name} />
          {showDistinctLeagueLogo ? (
            <img
              className={styles.leagueLogo}
              src={match.league_logo}
              alt=""
              loading="lazy"
              decoding="async"
              onError={(e) => {
                (e.currentTarget as HTMLImageElement).style.display = 'none';
              }}
            />
          ) : null}
          <span
            className={styles.league}
            title={[match.country_name, match.sport_name, match.league_name].filter(Boolean).join(' · ')}
          >
            {match.sport_name}
            {match.league_name ? ` · ${match.league_name}` : ''}
          </span>
        </div>
        <span className={`${styles.statusBadge} ${match.is_live ? styles.statusLive : ''}`}>
          {badgeText}
        </span>
      </div>

      <div className={styles.teams}>
        {hasTeams ? (
          <>
            <div className={styles.teamRow}>
              <div className={styles.teamInfo}>
                <SportTeamCrest logoUrl={match.home_logo} name={match.home_name} size={26} />
                <span className={styles.teamName} title={match.home_name}>
                  {match.home_name}
                </span>
                <SportFlagImg flagUrl={match.home_flag} alt="" compact />
              </div>
              <span className={styles.score}>{match.home_score ?? '-'}</span>
            </div>
            <div className={styles.teamRow}>
              <div className={styles.teamInfo}>
                <SportTeamCrest logoUrl={match.away_logo} name={match.away_name} size={26} />
                <span className={styles.teamName} title={match.away_name}>
                  {match.away_name}
                </span>
                <SportFlagImg flagUrl={match.away_flag} alt="" compact />
              </div>
              <span className={styles.score}>{match.away_score ?? '-'}</span>
            </div>
          </>
        ) : (
          <div className={styles.teamRow}>
            <div className={styles.teamInfo}>
              <SportTeamCrest
                logoUrl={match.home_logo || match.country_flag}
                name={match.event_title}
                size={26}
              />
              <span className={styles.teamName} title={match.event_title}>
                {match.event_title}
              </span>
              <SportFlagImg flagUrl={match.home_flag} alt="" compact />
            </div>
          </div>
        )}
      </div>

      <div className={styles.bottomRow}>
        <span className={styles.meta}>
          {match.has_stream ? `${Math.max(1, match.streams_count)} feed disponibili` : 'In attesa di feed'}
        </span>
        <div className={styles.actions}>
          {onDetails ? (
            <button
              type="button"
              className={styles.bookmarkBtn}
              onClick={onDetails}
              title="Statistiche, eventi e formazioni (VAZN)"
              aria-label="Dettagli evento"
            >
              <BarChart2 size={14} />
            </button>
          ) : null}
          {onToggleBookmark ? (
            <button
              type="button"
              className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
              onClick={onToggleBookmark}
              aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
            >
              <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
            </button>
          ) : null}
          <button
            type="button"
            className={`sc-btn-primary ${styles.watchBtn}`}
            onClick={onWatch}
            disabled={!match.has_stream && !match.is_live}
          >
            <Play size={13} />
            Guarda
          </button>
        </div>
      </div>
    </article>
  );
}
