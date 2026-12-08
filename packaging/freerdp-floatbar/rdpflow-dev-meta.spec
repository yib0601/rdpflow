Name:           rdpflow-dev
Version:        %{!?version:0.3.27}%{?version}
Release:        1%{?dist}
Summary:        RDPFlow dev meta-package (light flat adaptive floatbar)
License:        GPL-3.0-or-later
BuildArch:      noarch
Requires:       rdpflow = %{version}
Requires:       rdpflow-freerdp-floatbar >= 3.33.1-12

%description
Meta-package that installs the RDPFlow dev build together with its custom
FreeRDP X11 client (light flat, oversized, adaptive, fullscreen-only floatbar).
Installing this package with dnf pulls in every runtime dependency automatically.

%prep

%build

%install

%files

%changelog
* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.27-1
- Track rdpflow 0.3.27 (hover-hide connection bar) and rdpflow-freerdp-floatbar
  3.33.1-8 (slide animation, fixed show/hide desync, light icon rendering).
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.24-1
- Track rdpflow 0.3.24 (session end reasons) and rdpflow-freerdp-floatbar 3.33.1-6
  (first client built with the PulseAudio backend, so remote audio works).
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.23-2
- Require rdpflow-freerdp-floatbar >= 3.33.1-6: that is the first build with the
  PulseAudio backend compiled in, so remote audio and the microphone actually work.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.23-1
- Track rdpflow 0.3.23 and rdpflow-freerdp-floatbar 3.33.1-5 (connection bar no
  longer shivers half hidden).
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.25-1
- Track rdpflow 0.3.25 and rdpflow-freerdp-floatbar 3.33.1-7 (bar 1000x40, sticky).
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.22-1
- Track rdpflow 0.3.22.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.21-1
- Track rdpflow 0.3.21 and rdpflow-freerdp-floatbar 3.33.1-4 (floatbar build stamp + %check).
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.20-1
- Track rdpflow 0.3.20 and rdpflow-freerdp-floatbar 3.33.1-3.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.19-1
- Track the rdpflow version instead of a hardcoded one.
* Thu Dec 03 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.15-1
- Dev meta-package: pull rdpflow + custom floatbar freerdp and dependencies.
