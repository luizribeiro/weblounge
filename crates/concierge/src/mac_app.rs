//! Whether a page is shown in weblounge's Mac app, whose window has no
//! title bar: its pages then draw a strip to drag the window by, as native
//! windows have. The app says so in its User-Agent, so this only ever
//! changes how a page looks, never what anyone may do.

use axum::{extract::Request, http::HeaderMap, middleware::Next, response::Response};

use crate::platform::user_agent;

/// What the app's webview adds to Safari's User-Agent, before its version.
const USER_AGENT_TOKEN: &str = "weblounge-macos-app/";

// Pages build their layout far from the request, in every handler; a
// task-local spares each of them passing the header along.
tokio::task_local! {
    static IN_MAC_APP: bool;
}

/// Lets the pages a request renders know whether it came from the app.
pub async fn detect(request: Request, next: Next) -> Response {
    let in_app = sent_by_mac_app(request.headers());
    IN_MAC_APP.scope(in_app, next.run(request)).await
}

pub fn in_app() -> bool {
    IN_MAC_APP.try_with(|in_app| *in_app).unwrap_or(false)
}

fn sent_by_mac_app(headers: &HeaderMap) -> bool {
    user_agent(headers).is_some_and(|agent| agent.contains(USER_AGENT_TOKEN))
}

#[cfg(test)]
mod tests {
    use axum::http::{HeaderValue, header};

    use super::*;

    const SAFARI: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Safari/605.1.15";

    fn app(version: &str) -> String {
        format!(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) weblounge-macos-app/{version}"
        )
    }

    fn headers(user_agent: &str) -> HeaderMap {
        let mut headers = HeaderMap::new();
        let value = HeaderValue::from_str(user_agent).unwrap();
        headers.insert(header::USER_AGENT, value);
        headers
    }

    #[test]
    fn recognizes_releases_and_development_builds_of_the_app() {
        for version in ["0.4.0", "0.4.0+3", "dev"] {
            assert!(sent_by_mac_app(&headers(&app(version))), "{version}");
        }
    }

    #[test]
    fn takes_browsers_for_browsers() {
        let iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1";
        for agent in [SAFARI, iphone, "weblounge-macos-app"] {
            assert!(!sent_by_mac_app(&headers(agent)), "{agent}");
        }
        assert!(!sent_by_mac_app(&HeaderMap::new()));
    }

    #[test]
    fn takes_an_unreadable_user_agent_for_a_browser() {
        let mut headers = HeaderMap::new();
        let value = HeaderValue::from_bytes(b"weblounge-macos-app/\xff").unwrap();
        headers.insert(header::USER_AGENT, value);
        assert!(!sent_by_mac_app(&headers));
    }

    #[test]
    fn pages_rendered_outside_a_request_are_for_browsers() {
        assert!(!in_app());
    }
}
