import { useEffect, useState } from 'react';
import { Play, Search } from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ScenaSource } from '@/shared/types/scena.types';

export function GenericModulePage() {
  const { moduleId = '' } = useParams();
  const navigate = useNavigate();
  const [items, setItems] = useState<Array<Record<string, unknown>>>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!moduleId) return;
    setLoading(true);
    setError('');
    scenaClient
      .getGenericModuleHome(moduleId)
      .then((res) => setItems(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : 'Modulo non disponibile.'))
      .finally(() => setLoading(false));
  }, [moduleId]);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!moduleId || !query.trim()) return;
    setLoading(true);
    scenaClient
      .searchGenericModule(moduleId, query.trim())
      .then((res) => setItems(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : 'Ricerca non riuscita.'))
      .finally(() => setLoading(false));
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <h1>{moduleId}</h1>
        <form onSubmit={handleSearch} style={{ display: 'flex', gap: 8 }}>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`Cerca in ${moduleId}…`}
            style={{
              height: 36,
              padding: '0 12px',
              borderRadius: 8,
              border: '1px solid var(--purple-outline)',
              background: 'var(--search-bar-color)',
            }}
          />
          <button type="submit" className="sc-btn-primary">
            <Search size={14} />
            Cerca
          </button>
        </form>
      </div>

      {error ? (
        <div className="ft-card">
          <p>{error}</p>
          <button type="button" className="sc-btn-primary" style={{ marginTop: 10 }} onClick={() => navigate('/store')}>
            Apri lo Store
          </button>
        </div>
      ) : loading ? (
        <div className="ft-card">Caricamento contenuti…</div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 14 }}>
          {items.map((it, idx) => (
            <button
              key={String(it.id || idx)}
              type="button"
              className="ft-card"
              style={{ textAlign: 'left', display: 'flex', flexDirection: 'column', gap: 8 }}
              onClick={() =>
                navigate(
                  buildPlayerUrl({
                    source: moduleId as ScenaSource,
                    mediaId: String(it.id || idx),
                    title: String(it.title || it.id || moduleId),
                  })
                )
              }
            >
              <strong>{String(it.title || it.id || 'Contenuto')}</strong>
              <span style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                <Play size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />
                {String(it.subtitle || moduleId)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
