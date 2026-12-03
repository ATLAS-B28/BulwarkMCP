// Package middleware contains composable net/http middleware for the gateway.
package middleware

import "net/http"

// Middleware wraps an http.Handler with additional behavior.
type Middleware func(http.Handler) http.Handler

// Chain applies middleware so that the first listed runs first (outermost).
//
//	Chain(h, A, B, C)  ==>  A(B(C(h)))
func Chain(h http.Handler, m ...Middleware) http.Handler {
	for i := len(m) - 1; i >= 0; i-- {
		h = m[i](h)
	}
	return h
}
