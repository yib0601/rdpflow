# 安装：定制客户端随主包一起装

RPM/DEB 主包已经内置定制编译的 xfreerdp（`/opt/freerdp-floatbar/bin/xfreerdp`）
与它的三个共享库，装主包即可，不需要再单独安装 `rdpflow-freerdp-floatbar`。

## 用 dnf / apt 安装

```bash
sudo dnf install ./rdpflow-<version>-1.el9.x86_64.rpm      # Fedora / RHEL
sudo apt install ./rdpflow_<version>-1_amd64.deb           # Debian / Ubuntu
```

`dnf install` / `apt install` 会自动解析并安装 GTK4、Python、X11、OpenSSL、
Kerberos、ICU、cairo 等系统依赖。旧的 `rdpflow-freerdp-floatbar` 伴随包如果
已经安装，会由主包替换掉，避免 `/opt/freerdp-floatbar` 下文件冲突。

客户端需要一批动态库（X11 / OpenSSL / Kerberos / ICU / cairo / fuse3 / usb 等），
这些依赖由主包生成的 `Requires` / `Depends` 声明，包管理器会自动拉齐。

## 装完确认

```bash
/opt/freerdp-floatbar/bin/xfreerdp --version     # 3.33.1
strings -a /opt/freerdp-floatbar/bin/xfreerdp | grep rdpflow-floatbar-stamp
# rdpflow-floatbar-stamp:15
ldd /opt/freerdp-floatbar/bin/xfreerdp | grep 'not found'   # 应无输出
rdpflow --self-check | grep floatbar_stamp
```

## 启用连接栏

装完即生效，不需要 wrapper、不需要环境变量。`find_freerdp()` 会把
`/opt/freerdp-floatbar/bin/xfreerdp` 排在 `PATH` 里的系统 `xfreerdp` 之前，
所以装好主包后重启 RDPFlow 用的就是定制版。

连接栏只在全屏模式显示（`show:fullscreen`），并且需要 `SmartSizing` 或
`MultiTouchGestures` 打开才有毛玻璃采样；RDPFlow 默认下发 `/smart-sizing:on`。
