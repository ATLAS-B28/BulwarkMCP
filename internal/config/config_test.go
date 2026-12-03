package config

import (
	"log/slog"
	"testing"
	"time"
)

func env(m map[string]string) func(string) string {
	return func(k string) string { return m[k] }
}

func TestLoad(t *testing.T) {
	tests := []struct {
		name    string
		env     map[string]string
		wantErr bool
		check   func(t *testing.T, c Config)
	}{
		{name: "missing upstream", env: map[string]string{}, wantErr: true},
		{name: "bad scheme", env: map[string]string{"GATEWAY_UPSTREAM": "ftp://x"}, wantErr: true},
		{name: "no host", env: map[string]string{"GATEWAY_UPSTREAM": "http://"}, wantErr: true},
		{name: "bad timeout", env: map[string]string{"GATEWAY_UPSTREAM": "http://x:1", "GATEWAY_SHUTDOWN_TIMEOUT": "soon"}, wantErr: true},
		{name: "bad log level", env: map[string]string{"GATEWAY_UPSTREAM": "http://x:1", "GATEWAY_LOG_LEVEL": "loud"}, wantErr: true},
		{
			name: "defaults",
			env:  map[string]string{"GATEWAY_UPSTREAM": "http://localhost:3001"},
			check: func(t *testing.T, c Config) {
				if c.Addr != ":8080" || c.ShutdownTimeout != 10*time.Second || c.LogLevel != slog.LevelInfo {
					t.Fatalf("unexpected defaults: %+v", c)
				}
			},
		},
		{
			name: "overrides",
			env: map[string]string{
				"GATEWAY_UPSTREAM": "https://up.example.com", "GATEWAY_ADDR": ":9000",
				"GATEWAY_SHUTDOWN_TIMEOUT": "3s", "GATEWAY_LOG_LEVEL": "debug",
			},
			check: func(t *testing.T, c Config) {
				if c.Addr != ":9000" || c.ShutdownTimeout != 3*time.Second || c.LogLevel != slog.LevelDebug {
					t.Fatalf("unexpected config: %+v", c)
				}
			},
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			c, err := Load(env(tc.env))
			if (err != nil) != tc.wantErr {
				t.Fatalf("err = %v, wantErr %v", err, tc.wantErr)
			}
			if tc.check != nil {
				tc.check(t, c)
			}
		})
	}
}
