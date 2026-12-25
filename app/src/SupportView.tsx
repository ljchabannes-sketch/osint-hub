import { LIABILITY, REPO_URL, SUPPORT_LINKS } from "./support";

export function SupportView() {
  return (
    <div className="aiview">
      <h2>Soutenir le projet</h2>
      <p>
        OSINT Hub est gratuit et libre (AGPL-3.0). Pas de compte, pas d'abonnement, pas de publicité, pas de
        télémétrie : tout reste sur votre machine. Toutes les fonctions sont disponibles pour tout le monde.
      </p>
      <p className="muted">
        Si l'outil vous est utile, un don aide à payer le temps de développement et à ajouter de nouvelles sources.
        Il est entièrement facultatif et ne débloque rien de plus.
      </p>

      <section className="card">
        <h3>Faire un don</h3>
        {SUPPORT_LINKS.length === 0 ? (
          <p className="muted">Les liens de don seront ajoutés prochainement.</p>
        ) : (
          SUPPORT_LINKS.map((l) => (
            <div key={l.url} className="row">
              <a className="donate" href={l.url} target="_blank" rel="noreferrer">{l.label}</a>
              <span className="muted">{l.description}</span>
            </div>
          ))
        )}
        <p className="muted small">Le paiement se fait dans votre navigateur, sur le site du service choisi. L'application ne voit ni ne stocke aucune donnée de paiement.</p>
      </section>

      <section className="card">
        <h3>Autres façons d'aider</h3>
        <ul>
          <li>Signaler un bug ou proposer une idée{REPO_URL && <> sur <a href={`${REPO_URL}/issues`} target="_blank" rel="noreferrer">GitHub</a></>}.</li>
          <li>Ajouter un connecteur vers une source ouverte (voir le guide des contributeurs).</li>
          <li>Enrichir le catalogue d'outils OSINT.</li>
          <li>Parler du projet autour de vous.</li>
        </ul>
      </section>

      <section className="card">
        <h3>Usage et responsabilité</h3>
        <p>{LIABILITY}</p>
      </section>
    </div>
  );
}
