# dev 版安装：让包管理器自动补齐依赖

dev 版连接栏依赖一个定制编译的 xfreerdp（`/opt/freerdp-floatbar/bin/xfreerdp`）。
它动态链接一批系统库（X11 / OpenSSL / Kerberos / ICU / cairo / fuse3 / usb 等）。
**用户不需要手动装这些依赖**——用 `dnf install` 安装时，包管理器会根据 RPM 的
`Requires` 自动拉齐全部依赖。

## 关键：必须用 dnf install，不能用 rpm -i

- `dnf install ./xxx.rpm` → 自动解析并安装所有依赖 ✓
- `rpm -i ./xxx.rpm` → 不解析依赖，缺库就启动失败 ✗

## 一条命令安装 dev 版

三个 RPM 放在同一目录，一次装齐：

```bash
sudo dnf install -y \
  ./rdpflow-0.3.15-1.noarch.rpm \
  ./rdpflow-freerdp-floatbar-3.33.1-1.fc45.x86_64.rpm \
  ./rdpflow-dev-0.3.15-1.fc45.noarch.rpm
```

- `rdpflow`：应用本体（0.3.15，`show:fullscreen` 连接栏）
- `rdpflow-freerdp-floatbar`：定制 xfreerdp，装到 `/opt/freerdp-floatbar`
- `rdpflow-dev`：元包，用 `Requires` 把前两个串起来，保证依赖链完整

dnf 会自动装 GTK4 / libadwaita / PyGObject / cairo / krb5 / icu / fuse3 / 字体等
整条依赖链。全新 Fedora 实测：自动安装 272 个包，`Complete!`。

## RPM 依赖是怎么声明的

`rdpflow-freerdp-floatbar.spec` 在 `%install` 里把定制 xfreerdp 和 6 个
`lib*.so` 装进 `/opt`。rpmbuild 自动扫描 ELF 的 `DT_NEEDED`，生成 60 条
`Requires`（`libX11.so.6`、`libcairo.so.2`、`libkrb5.so.3`…）。同时包名
`Provides` 那 3 个 `libfreerdp3.so.3` 等，避免把自带库误当成外部依赖。

元包 `rdpflow-dev-meta.spec` 的 `Requires` 必须写在顶部 tags 区（`%description`
之前），不能夹在 `%description` 和 `%files` 之间——否则 rpm 当成描述正文，
依赖声明失效。

## 装完确认

```bash
/opt/freerdp-floatbar/bin/xfreerdp --version     # 3.33.1
ldd /opt/freerdp-floatbar/bin/xfreerdp | grep 'not found'   # 应无输出
rdpflow --version                                 # 0.3.15
```

## 启用 dev 连接栏

装完即生效，不需要 wrapper、不需要环境变量。`find_freerdp()` 会把
`/opt/freerdp-floatbar/bin/xfreerdp` 排在 `PATH` 里的系统 `xfreerdp` 之前，
所以 `rdpflow-freerdp-floatbar` 一装上，重启 RDPFlow 用的就是定制版。

确认实际用的是哪个：

```bash
rdpflow --self-check | grep freerdp
```

连接栏只在全屏模式显示（`show:fullscreen`）。若要临时切回系统原版（原生小蓝条）：

```bash
RDPFLOW_FREERDP=/usr/bin/xfreerdp rdpflow
```
