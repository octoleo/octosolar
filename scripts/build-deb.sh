#!/usr/bin/env bash
# One architecture-independent package for Ubuntu Noble and Resolute.
set -euo pipefail
umask 022
export LC_ALL=C
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

version=$(<VERSION)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Expected MAJOR.MINOR.PATCH in VERSION' >&2; exit 1; }
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 0)}
export SOURCE_DATE_EPOCH
[[ $SOURCE_DATE_EPOCH =~ ^[0-9]+$ ]] || { echo 'Invalid SOURCE_DATE_EPOCH' >&2; exit 1; }

mkdir -p dist
work=$(mktemp -d dist/.octosolar-XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
root=$work/package
install -Dm755 bin/octosolar "$root/usr/bin/octosolar"
install -Dm644 VERSION "$root/usr/lib/octosolar/VERSION"
install -dm755 "$root/usr/lib/octosolar/octosolar"
install -m644 octosolar/*.py "$root/usr/lib/octosolar/octosolar/"
install -Dm644 data/octosolar.service "$root/usr/lib/systemd/user/octosolar.service"
install -dm755 "$root/usr/lib/systemd/user-preset"
echo 'disable octosolar.service' > "$root/usr/lib/systemd/user-preset/50-octosolar.preset"
install -Dm644 data/octosolar.bash "$root/usr/share/bash-completion/completions/octosolar"
install -dm755 "$root/usr/share/man/man1" "$root/usr/share/doc/octosolar"
gzip -n -9 -c data/octosolar.1 > "$root/usr/share/man/man1/octosolar.1.gz"
gzip -n -9 -c README.md > "$root/usr/share/doc/octosolar/README.md.gz"
shopt -s nullglob globstar
for file in AGENTS.md docs/**/*.md examples/**/*.{md,py,toml,json,jsonl}; do
    install -Dm644 "$file" "$root/usr/share/doc/octosolar/$file"
done
shopt -u nullglob globstar
cat LICENSE packaging/LICENSE > "$root/usr/share/doc/octosolar/copyright"

install -dm755 "$root/DEBIAN"
{
    printf 'Version: %s\n' "$version"
    printf 'Installed-Size: %s\n' "$(find "$root/usr" -printf '%y %s\n' | awk '{n += ($1 == "f" ? int(($2 + 1023) / 1024) : 1)} END {print n}')"
    cat packaging/debian/control
} > "$root/DEBIAN/control"
install -m755 packaging/debian/{postinst,prerm,postrm} "$root/DEBIAN"
(cd "$root" && find usr -type f -print0 | sort -z | xargs -0 md5sum) > "$root/DEBIAN/md5sums"
find "$root" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
target="dist/octosolar_${version}_all.deb"
dpkg-deb --root-owner-group -Zxz -z6 --threads-max=1 --build "$root" "$work/package.deb"
mv -- "$work/package.deb" "$target"
printf '%s\n' "$target"
