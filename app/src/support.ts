/**
 * Liens de don du projet. Ils appartiennent au projet (pas à l'utilisateur) : renseignez-les ici
 * et dans `.github/FUNDING.yml`. Une liste vide affiche « liens à venir ».
 *
 * Règle : les dons sont facultatifs et ne débloquent aucune fonction. Pas de compte, pas de paiement
 * dans l'application : chaque lien s'ouvre dans le navigateur.
 */
export type SupportLink = { label: string; url: string; description: string };

export const SUPPORT_LINKS: SupportLink[] = [
  // { label: "GitHub Sponsors", url: "https://github.com/sponsors/VOTRE-COMPTE", description: "Don mensuel ou ponctuel via GitHub." },
  // { label: "Don ponctuel", url: "https://buy.stripe.com/VOTRE-LIEN", description: "Paiement sécurisé par Stripe, montant libre." },
];

export const REPO_URL = ""; // ex. "https://github.com/VOTRE-COMPTE/osint-hub"

export const LIABILITY = "OSINT Hub aide les journalistes, chercheurs et enquêteurs à consulter des sources ouvertes et légales. "
  + "Vous êtes seul responsable de vos recherches, de la vérification des résultats (les homonymes sont fréquents) et du respect de la loi, "
  + "notamment sur la vie privée et les données personnelles. Le logiciel est fourni sans garantie ; dans les limites permises par la loi, "
  + "ses auteurs ne répondent pas de l'usage qui en est fait. Harceler, surveiller ou nuire à une personne est interdit.";
