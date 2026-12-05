include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-terminal-center
PKG_VERSION:=1.2.0
PKG_RELEASE:=1
PKG_LICENSE:=MIT
PKG_LICENSE_FILES:=LICENSE

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-terminal-center
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Terminal Center and Traffic Policies
  DEPENDS:=+luci-base +rpcd +python3 +python3-sqlite3 +nftables-json +ip-full +tcpdump-mini
  PKGARCH:=all
endef

define Package/luci-app-terminal-center/conffiles
/etc/config/terminal_center
endef

define Build/Compile
endef

define Package/luci-app-terminal-center/install
	$(INSTALL_DIR) $(1)/usr/libexec/f50-center $(1)/etc/init.d $(1)/etc/config
	$(INSTALL_DATA) ./center.py ./connections.py ./dhcp_identity.py ./mdns_identity.py ./traffic.py ./smart.py ./applications.py ./device_catalog.py $(1)/usr/libexec/f50-center/
	if [ -f ./device-identification.json.gz ]; then $(INSTALL_DATA) ./device-identification.json.gz $(1)/usr/libexec/f50-center/; fi
	$(INSTALL_BIN) ./f50-center.init $(1)/etc/init.d/f50-center
	$(INSTALL_CONF) ./terminal_center.config $(1)/etc/config/terminal_center
	$(INSTALL_DIR) $(1)/usr/libexec/rpcd $(1)/usr/share/luci/menu.d $(1)/usr/share/rpcd/acl.d
	$(INSTALL_BIN) ./f50.center.rpc $(1)/usr/libexec/rpcd/f50.center
	$(INSTALL_DATA) ./luci-app-f50-center-menu.json $(1)/usr/share/luci/menu.d/luci-app-f50-center.json
	$(INSTALL_DATA) ./luci-app-f50-center-acl.json $(1)/usr/share/rpcd/acl.d/luci-app-f50-center.json
	$(INSTALL_DIR) $(1)/www/luci-static/resources/view
	$(INSTALL_DATA) ./f50-center.js ./f50-center.css $(1)/www/luci-static/resources/view/
	$(INSTALL_DIR) $(1)/www/luci-static/resources/view/terminal-center
	$(INSTALL_DATA) ./f50-traffic.js $(1)/www/luci-static/resources/view/terminal-center/traffic.js
	$(INSTALL_DATA) ./f50-smart.js $(1)/www/luci-static/resources/view/terminal-center/smart.js
	$(INSTALL_DATA) ./f50-journal.js $(1)/www/luci-static/resources/view/terminal-center/journal.js
endef

$(eval $(call BuildPackage,luci-app-terminal-center))
