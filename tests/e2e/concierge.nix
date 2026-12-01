{ vmTest, ... }:

vmTest {
  browsers.account-browser = ./clients/account-browser.py;
  browsers.invites-browser = ./clients/invites-browser.py;
  browsers.mac-app-browser = ./clients/mac-app-browser.py;
}
