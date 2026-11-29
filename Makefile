NAME    := unifi-doorbell-notifier
VERSION := $(shell sed -n 's/^__version__ = "\(.*\)"/\1/p' src/unifi_doorbell_notifier/__init__.py)
TARBALL := $(NAME)-$(VERSION).tar.gz
DISTDIR := $(CURDIR)/dist

DEBIAN_IMAGE ?= debian:trixie

.PHONY: all set-version check-version tarball arch deb deb-docker clean

all: arch

# Propagate the version from __init__.py to the packaging files and the man
# page. `make set-version VERSION=x.y.z` also rewrites __init__.py first.
# A new debian/changelog entry is added only if the top one differs.
set-version:
	@test -n "$(VERSION)" || { echo "no version found" >&2; exit 1; }
	sed -i 's/^__version__ = ".*"/__version__ = "$(VERSION)"/' \
		src/unifi_doorbell_notifier/__init__.py
	sed -i -e 's/^pkgver=.*/pkgver=$(VERSION)/' \
		-e "$$(grep -q '^pkgver=$(VERSION)$$' packaging/arch/PKGBUILD || \
			echo 's/^pkgrel=.*/pkgrel=1/')" packaging/arch/PKGBUILD
	sed -i '1s/^\.TH \([^ ]* [^ ]*\) [^ ]* "$(NAME) [^"]*"/.TH \1 $(shell date +%F) "$(NAME) $(VERSION)"/' \
		man/$(NAME).1
	@if ! head -1 debian/changelog | grep -q '($(VERSION))'; then \
		name=$${DEBFULLNAME:-$$(git config user.name)}; \
		email=$${DEBEMAIL:-$$(git config user.email)}; \
		{ printf '%s (%s) unstable; urgency=medium\n\n' $(NAME) $(VERSION); \
		  printf '  * New upstream release.\n\n'; \
		  printf ' -- %s <%s>  %s\n\n' "$$name" "$$email" "$$(date -R)"; \
		  cat debian/changelog; } > debian/changelog.new; \
		mv debian/changelog.new debian/changelog; \
		echo "debian/changelog: added $(VERSION) entry, edit it as needed"; \
	fi

# The package versions must match the Python package version.
check-version:
	@arch_ver=$$(sed -n 's/^pkgver=//p' packaging/arch/PKGBUILD); \
	deb_ver=$$(sed -n '1s/.*(\([^)-]*\).*).*/\1/p' debian/changelog); \
	man_ver=$$(sed -n '1s/^\.TH .*"$(NAME) \([^"]*\)".*/\1/p' man/$(NAME).1); \
	if [ "$$arch_ver" != "$(VERSION)" ] || [ "$$deb_ver" != "$(VERSION)" ] || \
	   [ "$$man_ver" != "$(VERSION)" ]; then \
		echo "version mismatch: python=$(VERSION) PKGBUILD=$$arch_ver debian=$$deb_ver man=$$man_ver" >&2; \
		exit 1; \
	fi

# Source tarball of the committed tree (uncommitted changes are not included).
tarball: check-version
	@mkdir -p $(DISTDIR)
	git archive --format=tar.gz --prefix=$(NAME)-$(VERSION)/ \
		-o $(DISTDIR)/$(TARBALL) HEAD

arch: tarball
	cp $(DISTDIR)/$(TARBALL) packaging/arch/
	cd packaging/arch && PKGDEST=$(DISTDIR) makepkg -f --cleanbuild

# On a Debian/Ubuntu host with build-essential and the Build-Depends.
deb: check-version
	dpkg-buildpackage -us -uc -b
	@mkdir -p $(DISTDIR)
	mv ../$(NAME)_$(VERSION)_* $(DISTDIR)/

# From any host with docker: builds the committed tree in $(DEBIAN_IMAGE).
deb-docker: tarball
	docker run --rm -v $(DISTDIR):/out $(DEBIAN_IMAGE) sh -euc '\
		apt-get update -qq; \
		apt-get install -qq -y --no-install-recommends build-essential \
			debhelper dh-python pybuild-plugin-pyproject python3-all \
			python3-hatchling >/dev/null; \
		cd /tmp; tar xzf /out/$(TARBALL); cd $(NAME)-$(VERSION); \
		dpkg-buildpackage -us -uc -b; \
		cp ../$(NAME)_$(VERSION)_* /out/; \
		chown $(shell id -u):$(shell id -g) /out/*'

clean:
	rm -rf $(DISTDIR) build .pybuild
	rm -rf packaging/arch/src packaging/arch/pkg packaging/arch/*.tar.gz
	rm -rf debian/.debhelper debian/$(NAME) debian/files debian/*.substvars \
		debian/*.debhelper.log debian/debhelper-build-stamp
