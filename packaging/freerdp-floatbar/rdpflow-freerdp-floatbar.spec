Name:           rdpflow-freerdp-floatbar
Version:        3.33.1
Release:        2%{?dist}
Summary:        Custom FreeRDP X11 client with light flat oversized floatbar for RDPFlow
License:        Apache-2.0
URL:            https://github.com/FreeRDP/FreeRDP
BuildArch:      x86_64

%description
Custom-built xfreerdp 3.33.1 with patched X11 floatbar:
- light flat colors (#F5F7FA bg, #202530 text)
- adaptive width: clamp(session_width - 2*120, 320, 1600)
- adaptive height: 5% of bar width, clamped to 36..72 px
- all metrics and the title font scale with Xft.dpi (dpi_scale = dpi/96)
Installed under /opt/freerdp-floatbar, isolated from the system freerdp.
rdpflow >= 0.3.18 picks it up on its own; RDPFLOW_FREERDP is only an override.

%install
mkdir -p %{buildroot}/opt/freerdp-floatbar/bin
mkdir -p %{buildroot}/opt/freerdp-floatbar/lib64
install -m 0755 /opt/freerdp-floatbar/bin/xfreerdp %{buildroot}/opt/freerdp-floatbar/bin/xfreerdp
for f in libfreerdp3.so.3 libfreerdp3.so.3.33.1 libfreerdp-client3.so.3 \
         libfreerdp-client3.so.3.33.1 libwinpr3.so.3 libwinpr3.so.3.33.1; do
  install -m 0755 /opt/freerdp-floatbar/lib64/$f %{buildroot}/opt/freerdp-floatbar/lib64/$f
done

%files
/opt/freerdp-floatbar/bin/xfreerdp
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3.33.1
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3.33.1
/opt/freerdp-floatbar/lib64/libwinpr3.so.3
/opt/freerdp-floatbar/lib64/libwinpr3.so.3.33.1

%changelog
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-2
- Rebuild from the DPI-adaptive client: height/font now follow Xft.dpi instead of fixed pixels.

* Wed Dec 03 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-1
- Custom floatbar build for RDPFlow dev branch.
