import { useEffect, useState } from 'react';
import {
  Download,
  ExternalLink,
  FolderArchive,
  HardDrive,
  RefreshCw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import {
  resolveModuleIcon,
  resolveModuleRoute,
  useStoreActions,
  useStoreOverview,
} from '../../hooks/useStore';
import styles from './store-hub.module.css';

function formatBytes(bytes: number | undefined): string {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function StorePage() {
  const navigate = useNavigate();
  const { data: overview, isLoading } = useStoreOverview();
  const { checkUpdates, markSeen, installModule, updateAll, uninstallModule, installZip } = useStoreActions();
  const [busyId, setBusyId] = useState<string>('');
  const [notice, setNotice] = useState<string>('');
  const [errMsg, setErrMsg] = useState<string>('');

  useEffect(() => {
    if (overview && overview.unread_new_count > 0) {
      markSeen.mutate();
    }
  }, [overview?.unread_new_count]);

  const handleInstall = (moduleId: string, label: string) => {
    setBusyId(moduleId);
    setNotice('');
    setErrMsg('');
    installModule.mutate(moduleId, {
      onSuccess: () => setNotice(`${label} installato/aggiornato con successo.`),
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Installazione non riuscita.'),
      onSettled: () => setBusyId(''),
    });
  };

  const handleUninstall = (moduleId: string, label: string) => {
    setBusyId(moduleId);
    setNotice('');
    setErrMsg('');
    uninstallModule.mutate(moduleId, {
      onSuccess: () => setNotice(`${label} disinstallato.`),
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Disinstallazione non riuscita.'),
      onSettled: () => setBusyId(''),
    });
  };

  const handleUpdateAll = () => {
    setNotice('');
    setErrMsg('');
    updateAll.mutate(undefined, {
      onSuccess: (res) => {
        if (res.failed.length > 0) {
          setErrMsg(`Aggiornati: ${res.updated.length}. Falliti: ${res.failed.map((f) => `${f.id} (${f.error})`).join(', ')}`);
        } else {
          setNotice(`Aggiornamento completato (${res.updated.length} app).`);
        }
      },
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Errore durante Aggiorna tutto.'),
    });
  };

  const handleInstallFromZip = async () => {
    setNotice('');
    setErrMsg('');
    const pick = await window.scena?.pickModuleZip?.();
    if (!pick || pick.canceled || !pick.filePath) return;
    installZip.mutate(
      { zipPath: pick.filePath },
      {
        onSuccess: () => setNotice('Modulo installato da file .zip firmato.'),
        onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Verifica o installazione .zip fallita.'),
      }
    );
  };

  const installed = overview?.installed || [];
  const updates = overview?.updates || [];
  const discover = overview?.discover || [];

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          <h1>Store &amp; Le mie app</h1>
          <p className={styles.subtitle}>
            SCENA Core v{overview?.core_version || '0.1.0'} · Scarica, aggiorna o rimuovi ogni app dal catalogo firmato GitHub.
          </p>
        </div>

        <div className={styles.headerActions}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => {
              setNotice('');
              setErrMsg('');
              checkUpdates.mutate(true);
            }}
            disabled={checkUpdates.isPending}
          >
            <RefreshCw size={15} />
            {checkUpdates.isPending ? 'Controllo…' : 'Controlla aggiornamenti'}
          </button>

          {window.scena?.pickModuleZip ? (
            <button
              type="button"
              className="sc-btn-secondary"
              onClick={handleInstallFromZip}
              disabled={installZip.isPending}
              title="Installa un pacchetto .zip firmato (.zip + .zip.sig)"
            >
              <FolderArchive size={15} />
              Installa da file (.zip)
            </button>
          ) : null}
        </div>
      </header>

      {overview?.offline ? (
        <div className={styles.bannerWarn} role="status">
          Catalogo remoto non raggiungibile ({overview.catalog_error || 'offline'}). Le app già installate continuano a funzionare normalmente.
        </div>
      ) : null}
      {errMsg ? <div className={styles.bannerErr} role="alert">{errMsg}</div> : null}
      {notice ? <div className={styles.bannerOk} role="status">{notice}</div> : null}

      {updates.length > 0 ? (
        <section className={styles.section} aria-label="Aggiornamenti disponibili">
          <div className={styles.sectionHeader}>
            <h2>Aggiornamenti disponibili ({updates.length})</h2>
            <button
              type="button"
              className="sc-btn-primary"
              onClick={handleUpdateAll}
              disabled={updateAll.isPending}
            >
              <Download size={15} />
              {updateAll.isPending ? 'Aggiornamento…' : 'Aggiorna tutto'}
            </button>
          </div>

          <div className={styles.grid}>
            {updates.map((app) => (
              <article key={app.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(app.id, true)} alt={app.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{app.name}</span>
                      <span className={styles.verBadge}>
                        v{app.installed_version} → v{app.version}
                      </span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{app.category}</span>
                      <span className={styles.sizeBadge} title="Dimensione download pacchetto">
                        <Download size={11} />
                        {formatBytes(app.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{app.changelog || app.description}</p>
                <div className={styles.cardFooter}>
                  <span className={styles.metaText}>
                    {app.core_compatible ? `Core >= ${app.min_core}` : app.core_requirement_message}
                  </span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!app.core_compatible || busyId === app.id}
                    onClick={() => handleInstall(app.id, app.name)}
                  >
                    <Download size={14} />
                    {!app.core_compatible
                      ? app.core_requirement_message
                      : busyId === app.id
                        ? 'Aggiorno…'
                        : 'Aggiorna'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      <section className={styles.section} aria-label="App installate">
        <div className={styles.sectionHeader}>
          <h2>App installate ({installed.length})</h2>
          {installed.length > 0 && overview?.total_installed_size ? (
            <span className={styles.sizeBadge}>
              <HardDrive size={12} />
              Totale su disco: {formatBytes(overview.total_installed_size)}
            </span>
          ) : null}
        </div>

        {installed.length === 0 ? (
          <div className={`ft-card ${styles.emptyBox}`}>
            Nessuna app installata sul dispositivo. Scegli le app che desideri dalla sezione <strong>Scopri / Nuove app</strong> qui sotto.
          </div>
        ) : (
          <div className={styles.grid}>
            {installed.map((mod) => (
              <article key={mod.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(mod.id, true)} alt={mod.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{mod.name}</span>
                      <span className={styles.verBadge}>v{mod.version}</span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{mod.category}</span>
                      <span className={styles.sizeBadge} title="Spazio occupato sul disco">
                        <HardDrive size={11} />
                        {formatBytes(mod.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{mod.description}</p>
                <div className={styles.cardFooter}>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    onClick={() => navigate(resolveModuleRoute(mod))}
                  >
                    <ExternalLink size={14} />
                    Apri
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={busyId === mod.id}
                    onClick={() => handleUninstall(mod.id, mod.name)}
                  >
                    <Trash2 size={14} />
                    {busyId === mod.id ? 'Rimozione…' : 'Disinstalla'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className={styles.section} aria-label="Scopri nuove app">
        <div className={styles.sectionHeader}>
          <h2>
            <Sparkles size={16} style={{ verticalAlign: '-2px', marginRight: 6, color: 'var(--accent-fg)' }} />
            Scopri / Nuove app ({discover.length})
          </h2>
        </div>

        {isLoading ? (
          <div className={`ft-card ${styles.emptyBox}`}>Caricamento catalogo remoto…</div>
        ) : discover.length === 0 ? (
          <div className={`ft-card ${styles.emptyBox}`}>
            {overview?.offline
              ? 'Impossibile caricare il catalogo remoto (verifica connessione o URL catalogo in Impostazioni).'
              : 'Hai già installato tutte le app disponibili nel catalogo!'}
          </div>
        ) : (
          <div className={styles.grid}>
            {discover.map((app) => (
              <article key={app.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(app.id, false)} alt={app.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{app.name}</span>
                      {app.is_new ? <span className={styles.newBadge}>Nuovo</span> : null}
                      <span className={styles.verBadge}>v{app.version}</span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{app.category}</span>
                      <span className={styles.sizeBadge} title="Dimensione download pacchetto">
                        <HardDrive size={11} />
                        {formatBytes(app.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{app.description}</p>
                <div className={styles.cardFooter}>
                  <span className={styles.metaText}>
                    {app.core_compatible ? `SCENA >= ${app.min_core}` : app.core_requirement_message}
                  </span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!app.core_compatible || busyId === app.id}
                    onClick={() => handleInstall(app.id, app.name)}
                  >
                    <Download size={14} />
                    {!app.core_compatible
                      ? app.core_requirement_message
                      : busyId === app.id
                        ? 'Installazione…'
                        : 'Installa'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
