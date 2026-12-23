#!/bin/sh
# Construit un dépôt apt signé à partir de fichiers .deb.
#   scripts/build-apt-repo.sh <dossier des .deb> <dossier de sortie>
# La clé de signature doit être dans le trousseau gpg courant (GNUPGHOME), son empreinte dans APT_KEY_ID.
set -eu

debs=$1
out=$2
: "${APT_KEY_ID:?empreinte de la clé de signature manquante}"

[ ! -e "$out" ] || { echo "$out existe déjà" >&2; exit 1; }
mkdir -p "$out/pool/main" "$out/dists/stable/main/binary-amd64"

found=0
for deb in "$debs"/*.deb; do
  [ -f "$deb" ] || continue
  pkg=$(dpkg-deb -f "$deb" Package)
  arch=$(dpkg-deb -f "$deb" Architecture)
  [ "$pkg" = osint-hub ] && [ "$arch" = amd64 ] || { echo "paquet inattendu : $deb ($pkg, $arch)" >&2; exit 1; }
  cp "$deb" "$out/pool/main/${pkg}_$(dpkg-deb -f "$deb" Version)_$arch.deb"
  found=1
done
[ "$found" = 1 ] || { echo "aucun .deb dans $debs" >&2; exit 1; }

cd "$out"
apt-ftparchive packages pool/main > dists/stable/main/binary-amd64/Packages
gzip -9kn dists/stable/main/binary-amd64/Packages
# Écrit hors de dists/ pour que Release ne se liste pas lui-même.
apt-ftparchive \
  -o APT::FTPArchive::Release::Origin="OSINT Hub" \
  -o APT::FTPArchive::Release::Label="OSINT Hub" \
  -o APT::FTPArchive::Release::Suite=stable \
  -o APT::FTPArchive::Release::Codename=stable \
  -o APT::FTPArchive::Release::Architectures=amd64 \
  -o APT::FTPArchive::Release::Components=main \
  release dists/stable > Release.tmp
mv Release.tmp dists/stable/Release

gpg --batch --yes --local-user "$APT_KEY_ID" --clearsign -o dists/stable/InRelease dists/stable/Release
gpg --batch --yes --local-user "$APT_KEY_ID" --armor --detach-sign -o dists/stable/Release.gpg dists/stable/Release
gpg --batch --yes --export "$APT_KEY_ID" > osint-hub.gpg
[ -s osint-hub.gpg ]
echo "dépôt apt prêt : $out"
