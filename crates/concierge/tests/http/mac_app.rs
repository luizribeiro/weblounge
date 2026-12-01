//! Pages shown in weblounge's Mac app, which says so in its User-Agent.

use axum::{
    body::Body,
    http::{Request, header},
};

use crate::{MAC, Site, body_text};

const APP: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) weblounge-macos-app/0.4.0+3";
const IN_APP: &str = r#"<html lang="en" class="mac-app">"#;
const IN_BROWSER: &str = r#"<html lang="en">"#;
const DRAG_STRIP: &str = r#"<header class="site-header" data-tauri-drag-region="deep">"#;

impl Site {
    /// The page at `path`, as a browser that says it's `user_agent` sees it.
    async fn page_on(&self, path: &str, cookie: Option<&str>, user_agent: &str) -> String {
        let mut request = Request::get(path).header(header::USER_AGENT, user_agent);
        if let Some(cookie) = cookie {
            request = request.header(header::COOKIE, cookie);
        }
        body_text(self.send(request.body(Body::empty()).unwrap()).await).await
    }
}

#[tokio::test]
async fn the_app_gets_its_pages_marked() {
    let site = Site::start().await;
    let page = site.page_on("/signin", None, APP).await;
    assert!(page.contains(IN_APP), "{page}");
    assert!(page.contains(DRAG_STRIP), "{page}");
}

#[tokio::test]
async fn browsers_get_the_same_page_as_ever() {
    let site = Site::start().await;
    let safari = site.page_on("/signin", None, MAC).await;
    assert!(safari.contains(IN_BROWSER), "{safari}");
    assert!(!safari.contains("mac-app"), "{safari}");
    assert!(!safari.contains("data-tauri-drag-region"), "{safari}");
    let without_agent = body_text(site.get("/signin", None).await).await;
    assert_eq!(safari, without_agent);
}

#[tokio::test]
async fn members_pages_and_error_pages_are_marked_in_the_app_too() {
    let site = Site::start().await;
    site.add_member("alice").await;
    let cookie = site.sign_in("alice").await;
    for path in ["/help", "/no-such-page"] {
        let page = site.page_on(path, Some(&cookie), APP).await;
        assert!(page.contains(IN_APP), "{path}: {page}");
        assert!(page.contains(DRAG_STRIP), "{path}: {page}");
        assert!(page.contains("Sign out"), "{path}: {page}");
    }
}

#[tokio::test]
async fn pages_answering_a_form_are_marked_in_the_app() {
    let site = Site::start().await;
    let form = [("nick", "nobody"), ("password", "not-the-password")];
    let headers = [
        (header::ORIGIN.as_str(), crate::PUBLIC_URL),
        (header::USER_AGENT.as_str(), APP),
    ];
    let response = site.post_with("/signin", &form, None, &headers).await;
    let page = body_text(response).await;
    assert!(page.contains(IN_APP), "{page}");
}
