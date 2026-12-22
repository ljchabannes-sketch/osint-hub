#!/bin/sh
# Installe OSINT Hub pour l'utilisateur courant (sans sudo) à partir de l'AppImage :
#   - commande `osint-hub` dans ~/.local/bin (lancement depuis le terminal)
#   - entrée de menu et icône, pour que le logo apparaisse dans la barre des tâches
#
#   sh install-linux.sh                      # télécharge la dernière version publiée
#   sh install-linux.sh OSINT*.AppImage      # ou installe un fichier déjà téléchargé
#   sh install-linux.sh --uninstall
set -eu

REPO="ljchabannes-sketch/osint-hub"
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
TARGET="$HOME/.local/lib/osint-hub/OSINT-Hub.AppImage"

if [ "${1:-}" = "--uninstall" ]; then
  rm -f "$BIN/osint-hub" "$APPS/osint-hub.desktop" "$ICONS/osint-hub.png" "$TARGET"
  echo "OSINT Hub désinstallé (vos données locales sont conservées dans ~/.local/share/osint-hub)."
  exit 0
fi

mkdir -p "$BIN" "$APPS" "$ICONS" "$(dirname "$TARGET")"

if [ -n "${1:-}" ]; then
  cp "$1" "$TARGET"
else
  echo "Recherche de la dernière version publiée…"
  meta=$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest")
  url=$(printf '%s' "$meta" | grep -o '"browser_download_url": *"[^"]*\.AppImage"' | head -n1 | cut -d'"' -f4)
  tag=$(printf '%s' "$meta" | grep -o '"tag_name": *"v[^"]*"' | head -n1 | cut -d'"' -f4)
  [ -n "$url" ] || { echo "Aucune AppImage publiée trouvée sur github.com/$REPO/releases." >&2; exit 1; }
  dl=$(mktemp)
  curl -fL --progress-bar "$url" -o "$dl"
  # Vérifie que le fichier a bien été construit par le workflow de publication de ce dépôt (attestation GitHub)
  if command -v gh >/dev/null 2>&1; then
    # construit par le workflow de publication, à partir de l'étiquette de cette version
    gh attestation verify "$dl" -R "$REPO" --signer-workflow "$REPO/.github/workflows/release.yml" \
      --source-ref "refs/tags/$tag" >/dev/null || { rm -f "$dl"; echo "Vérification de l'origine échouée : installation annulée." >&2; exit 1; }
    echo "Origine vérifiée (attestation GitHub)."
  elif [ "${OSINT_HUB_SKIP_VERIFY:-}" != "1" ]; then
    rm -f "$dl"
    echo "Pour vérifier l'origine du fichier, installez GitHub CLI (gh), ou relancez avec OSINT_HUB_SKIP_VERIFY=1 à vos risques." >&2
    exit 1
  fi
  mv "$dl" "$TARGET"
fi
chmod +x "$TARGET"

# icône extraite de l'AppImage elle-même
tmp=$(mktemp -d)
( cd "$tmp" && "$TARGET" --appimage-extract '*.png' >/dev/null 2>&1 || true )
# les icônes à la racine de l'AppImage sont parfois des liens vers des fichiers non extraits : on prend un vrai fichier
icon=$(find "$tmp/squashfs-root" -maxdepth 1 -type f -name '*.png' 2>/dev/null | head -n1)
[ -n "$icon" ] && cp "$icon" "$ICONS/osint-hub.png"
rm -rf "$tmp"

ln -sf "$TARGET" "$BIN/osint-hub"

# StartupWMClass doit correspondre à l'identifiant de la fenêtre : c'est ce qui affiche le logo dans la barre des tâches
cat > "$APPS/osint-hub.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OSINT Hub
Comment=Enquête en sources ouvertes, locale et sourcée
Exec=$BIN/osint-hub
Icon=osint-hub
StartupWMClass=osint-hub
Categories=Utility;Network;
Terminal=false
EOF
update-desktop-database "$APPS" >/dev/null 2>&1 || true
gtk-update-icon-cache -q "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true

echo "Installé. Lancez « osint-hub » dans un terminal, ou OSINT Hub depuis le menu."
case ":$PATH:" in *":$BIN:"*) ;; *) echo "Ajoutez $BIN à votre PATH : echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc" ;; esac
