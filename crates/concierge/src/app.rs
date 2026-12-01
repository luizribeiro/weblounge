use std::sync::Arc;

use axum::{
    Router,
    extract::{Path, State},
    http::StatusCode,
    middleware::{self, map_response},
    response::{IntoResponse, Redirect},
    routing::{MethodRouter, get, post},
};
use ergo_api::Client;
use outbox::Outbox;

use crate::{
    assets::{self, Assets},
    auth,
    background::Background,
    config::IrcServer,
    cors, csrf,
    db::Db,
    house::HouseAccounts,
    mac_app,
    oauth::{IntrospectionSecrets, WebClients},
    origin::{FilesOrigin, SiteOrigin},
    rate_limit::{AddressLimiter, Limiter, MailLimiter, UploadLimiter},
    reset_mail, routes, session,
    uploads::Store,
};

/// What every request handler shares.
pub struct App {
    pub assets: Assets,
    pub db: Db,
    /// Where the site leaves mail for concierge-mailer to send.
    pub outbox: Outbox,
    pub ergo: Client,
    pub sessions: session::Hasher,
    pub limiter: Limiter,
    pub lookups: AddressLimiter,
    pub oauth_requests: AddressLimiter,
    pub verifications: AddressLimiter,
    /// Work requests answer without waiting for.
    pub background: Background,
    /// Asking for reset links and using them, by client address.
    pub recoveries: AddressLimiter,
    /// Making, resetting and deleting bots, by client address.
    pub bot_changes: AddressLimiter,
    /// Verification links mailed lately.
    pub mailed_links: MailLimiter,
    pub reset_links: MailLimiter,
    /// The site's origin, which forms must post from.
    pub public_url: SiteOrigin,
    /// What invite links start with; the code follows.
    pub invite_links: String,
    /// The web clients, which sign members in through our OAuth server.
    pub web_clients: WebClients,
    /// What the introspection clients authenticate with.
    pub introspection_secrets: IntrospectionSecrets,
    /// Where members point their IRC clients.
    pub irc_server: IrcServer,
    /// How long Ergo keeps chat history, in seconds.
    pub history_expiry: i64,
    /// The names nobody may sign up or make a bot under.
    pub house_accounts: HouseAccounts,
    /// Where uploads are handed to the scrubber, and stored.
    pub uploads: Store,
    /// Where uploads are served from.
    pub files_url: FilesOrigin,
    /// Uploads stored lately, by account.
    pub recent_uploads: UploadLimiter,
}

pub type AppState = Arc<App>;

impl App {
    /// Stops counting the links the mailer deleted unsent against their
    /// members, who never got them.
    pub async fn give_back_unsent_links(&self) {
        match self.outbox.take_unsent().await {
            Ok(unsent) => {
                self.mailed_links.refund(&unsent);
                self.reset_links.refund(&unsent);
            }
            Err(error) => eprintln!("Reading the links deleted unsent failed: {error}"),
        }
    }
}

pub fn router(app: App) -> Router {
    let public_url = app.public_url.clone();
    let web_clients = app.web_clients.clone();
    let upload_clients = web_clients.clone();
    let state = Arc::new(app);
    // Unknown paths are members' too, so signed-out visitors can't tell
    // which pages exist.
    let member_pages = Router::new()
        .route(
            "/",
            get(routes::home::show).layer(map_response(routes::no_store)),
        )
        .route(
            "/account",
            get(routes::account::show).layer(map_response(routes::no_store)),
        )
        .route(
            "/settings",
            post(routes::account::update).layer(map_response(routes::no_store)),
        )
        .route(
            "/verification-link",
            post(routes::account::send_link).layer(map_response(routes::no_store)),
        )
        .route(
            "/password",
            post(routes::password::change).layer(map_response(routes::no_store)),
        )
        .route("/irc", get(|| async { Redirect::permanent("/account") }))
        .route(
            "/invites",
            get(routes::invites::show)
                .post(routes::invites::create)
                .layer(map_response(routes::no_store)),
        )
        .route(
            "/invites/revoke",
            get(routes::invites::confirm_revoke)
                .post(routes::invites::revoke)
                .layer(map_response(routes::no_store)),
        )
        .route(
            "/bots",
            get(routes::bots::show)
                .post(routes::bots::create)
                .layer(map_response(routes::no_store)),
        )
        .route(
            "/bots/{name}/password",
            get(routes::bots::confirm_reset)
                .post(routes::bots::reset)
                .layer(map_response(routes::no_store)),
        )
        .route(
            "/bots/{name}/delete",
            get(routes::bots::confirm_delete)
                .post(routes::bots::delete)
                .layer(map_response(routes::no_store)),
        )
        .route(
            routes::uploads::PATH,
            get(routes::uploads::show).layer(map_response(routes::no_store)),
        )
        .route(
            "/uploads/{id}/delete",
            get(routes::uploads::confirm_delete)
                .post(routes::uploads::delete)
                .layer(map_response(routes::no_store)),
        )
        .route("/bots/name", post(routes::checks::bot_name))
        .route(routes::help::PATH, get(routes::help::index))
        .route("/help/{slug}", get(routes::help::show))
        .route(routes::clients::PATH, get(routes::clients::index))
        .route(routes::clients::ALL_PATH, get(routes::clients::all))
        .route(
            &format!("{}/{{slug}}", routes::clients::PATH),
            get(routes::clients::show),
        )
        .route(
            &format!("{}/{{slug}}/certificate", routes::clients::PATH),
            get(routes::certificates::show),
        )
        .route(routes::clients::OLD_PATH, get(routes::clients::moved))
        .route(
            &format!("{}/{{*rest}}", routes::clients::OLD_PATH),
            get(routes::clients::moved),
        )
        .fallback(|| async { routes::not_found() })
        .layer(middleware::from_fn(auth::members_only));
    // Only what's needed to get in, or to read the terms of joining before
    // signing up, is open to signed-out visitors.
    let pages = Router::new()
        .route(
            "/signin",
            get(routes::signin::show).post(routes::signin::submit),
        )
        .route("/signout", post(routes::signin::sign_out))
        .route("/signup/nick", post(routes::checks::nick))
        .route("/signup/invite", post(routes::checks::invite))
        .route("/password-rules.json", get(routes::checks::password_rules))
        .route("/rules", get(routes::pages::rules))
        .route("/privacy", get(routes::pages::privacy))
        .route(
            routes::oauth::AUTHORIZE_PATH,
            get(routes::oauth::authorize).layer(map_response(routes::no_store)),
        )
        .route(
            "/invite",
            get(routes::invite::show)
                .post(routes::invite::redeem)
                .layer(map_response(routes::no_store)),
        )
        .route(
            "/verify",
            get(routes::verify::show)
                .post(routes::verify::confirm)
                .layer(map_response(routes::no_store)),
        )
        .route(
            reset_mail::RESET_PATH,
            get(routes::reset::show)
                .post(routes::reset::reset)
                .layer(map_response(routes::no_store)),
        )
        .route(
            reset_mail::FORGOT_PATH,
            get(routes::reset::forgot)
                .post(routes::reset::ask)
                .layer(map_response(routes::no_store)),
        )
        .merge(member_pages)
        .layer(middleware::from_fn_with_state(state.clone(), auth::resolve))
        .layer(middleware::from_fn_with_state(
            state.clone(),
            routes::error_pages,
        ))
        .layer(middleware::from_fn(mac_app::detect));
    // The web clients call these from their own origins, so they sit
    // outside the guard for our pages; the token endpoint takes posts from
    // those origins alone, and PKCE and single-use codes protect it.
    let webchat_api = Router::new()
        .route(routes::oauth::METADATA_PATH, get(routes::oauth::metadata))
        .route(
            routes::oauth::TOKEN_PATH,
            post(routes::oauth::token)
                .layer(map_response(routes::no_store))
                .layer(middleware::from_fn_with_state(
                    web_clients.clone(),
                    csrf::guard_web_clients,
                )),
        )
        .layer(middleware::from_fn_with_state(
            web_clients,
            cors::allow_web_clients,
        ));
    let router = Router::new()
        .merge(pages)
        .route("/healthz", get(|| async { "ok" }))
        .route(&format!("{}{{file}}", assets::URL_PREFIX), get(asset))
        .layer(middleware::from_fn_with_state(public_url, csrf::guard_site))
        .merge(webchat_api)
        // The web clients post to these with the members' session cookie,
        // which the handlers and their CORS grant guard instead of our
        // pages' guard.
        .route(
            routes::oauth::SESSION_TOKEN_PATH,
            session_endpoint(post(routes::oauth::session_token), &state),
        )
        .route(
            routes::oauth::SIGN_OUT_PATH,
            session_endpoint(post(routes::oauth::sign_out), &state),
        )
        // Ergo calls this, not a browser, and authenticates with its secret.
        .route(
            routes::oauth::INTROSPECTION_PATH,
            post(routes::oauth::introspect).layer(map_response(routes::no_store)),
        )
        // IRC clients post uploads with the credentials they log in with,
        // through files.weblounge.org alone; nginx keeps it off this site.
        .route(
            routes::upload::PATH,
            post(routes::upload::upload)
                .options(routes::upload::options)
                .layer(middleware::from_fn_with_state(
                    routes::upload::cors(upload_clients),
                    cors::allow_web_clients_with_credentials,
                )),
        )
        .with_state(state);
    // Pages reload themselves when the dev loop restarts concierge.
    #[cfg(debug_assertions)]
    let router = router.layer(tower_livereload::LiveReloadLayer::new());
    router
}

/// `endpoint`, for the web clients' pages to post to with the members'
/// session cookie, after asking the browser's leave.
fn session_endpoint(endpoint: MethodRouter<AppState>, state: &AppState) -> MethodRouter<AppState> {
    endpoint
        .options(cors::preflight)
        .layer(map_response(routes::no_store))
        .layer(middleware::from_fn_with_state(state.clone(), auth::resolve))
        .layer(middleware::from_fn_with_state(
            routes::oauth::session_cors(state.web_clients.clone()),
            cors::allow_web_clients_with_credentials,
        ))
}

async fn asset(State(app): State<AppState>, Path(file): Path<String>) -> impl IntoResponse {
    app.assets.response(&file).ok_or(StatusCode::NOT_FOUND)
}
