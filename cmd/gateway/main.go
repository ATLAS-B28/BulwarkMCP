// Command gateway runs the MCP security gateway.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/ATLAS-B28/mcp-gateway/internal/auth"
	"github.com/ATLAS-B28/mcp-gateway/internal/config"
	"github.com/ATLAS-B28/mcp-gateway/internal/middleware"
	"github.com/ATLAS-B28/mcp-gateway/internal/policy"
	"github.com/ATLAS-B28/mcp-gateway/internal/proxy"
	"github.com/ATLAS-B28/mcp-gateway/internal/ratelimit"
	"github.com/ATLAS-B28/mcp-gateway/internal/rpc"
	"github.com/ATLAS-B28/mcp-gateway/internal/scan"
)

func main() {
	if err := run(); err != nil {
		slog.Error("fatal", slog.Any("err", err))
		os.Exit(1)
	}
}

func run() error {
	cfg, err := config.Load(os.Getenv)
	if err != nil {
		return err
	}
	var logOut io.Writer = os.Stdout
	if cfg.EventLog != "" {
		f, err := os.OpenFile(cfg.EventLog, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
		if err != nil {
			return fmt.Errorf("open event log: %w", err)
		}
		defer f.Close()
		logOut = io.MultiWriter(os.Stdout, f)
	}
	log := slog.New(slog.NewJSONHandler(logOut, &slog.HandlerOptions{Level: cfg.LogLevel}))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	// Built inside-out. Request flow (outermost first):
	//   authenticate -> rate limit -> parse body -> tool policy -> reverse proxy
	// Auth and the limiter both run before any request body is read.
	var modify func(*http.Response) error
	if mode, _ := scan.ParseMode(cfg.ScanMode); mode != scan.ModeOff {
		modify = scan.NewGuard(mode, cfg.ScanMaxBytes).Hook
		log.Info("response scanning enabled", slog.String("mode", string(mode)))
	}
	var upstream http.Handler = proxy.New(cfg.Upstream, log, modify)

	if len(cfg.ToolsAllow) > 0 || len(cfg.ToolsDeny) > 0 {
		upstream = policy.Middleware(policy.New(cfg.ToolsAllow, cfg.ToolsDeny))(upstream)
		log.Info("tool policy enabled", slog.Any("allow", cfg.ToolsAllow), slog.Any("deny", cfg.ToolsDeny))
	}

	upstream = rpc.Middleware(cfg.MaxBodyBytes, 10*time.Second)(upstream)

	var store *auth.Store
	if len(cfg.APIKeys) > 0 {
		var err error
		if store, err = auth.NewStore(cfg.APIKeys); err != nil {
			return err
		}
	}

	if cfg.RateRPS > 0 {
		lim, err := ratelimit.New(cfg.RateRPS, cfg.RateBurst)
		if err != nil {
			return err
		}
		go lim.Run(ctx) // evicts idle buckets until shutdown

		keyFn := ratelimit.ClientIP
		if store != nil {
			keyFn = auth.RateLimitKey(ratelimit.ClientIP) // limit per client, not per IP
		}
		upstream = ratelimit.Middleware(lim, keyFn)(upstream)
		log.Info("rate limiting enabled", slog.Float64("rps", cfg.RateRPS), slog.Int("burst", cfg.RateBurst))
	}

	if store != nil {
		upstream = auth.Middleware(store)(upstream)
		log.Info("authentication enabled", slog.Int("clients", len(cfg.APIKeys)))
	} else {
		log.Warn("authentication DISABLED: set GATEWAY_API_KEYS to require API keys")
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) { // open: no auth, no limit
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("ok"))
	})
	mux.Handle("/", upstream)

	// Order matters: first listed is outermost. Recover sits innermost so a panic
	// is converted to a 500 *before* Logging records the status.
	handler := middleware.Chain(mux,
		middleware.RequestID,
		middleware.Logging(log),
		middleware.Recover(log),
	)

	srv := &http.Server{
		Addr:              cfg.Addr,
		Handler:           handler,
		ReadHeaderTimeout: 5 * time.Second, // slowloris protection
		// No WriteTimeout: it would kill long-lived SSE streams.
	}

	errCh := make(chan error, 1)
	go func() {
		log.Info("gateway listening", slog.String("addr", cfg.Addr), slog.String("upstream", cfg.Upstream.String()))
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
		close(errCh)
	}()

	select {
	case err := <-errCh:
		return err
	case <-ctx.Done():
		log.Info("shutting down", slog.Duration("grace", cfg.ShutdownTimeout))
	}

	shutdownCtx, cancel := context.WithTimeout(context.Background(), cfg.ShutdownTimeout)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		return err
	}
	log.Info("shutdown complete")
	return nil
}
