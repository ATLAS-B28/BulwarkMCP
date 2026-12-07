package main

import (
	"fmt"
	"os"

	"github.com/ATLAS-B28/mcp-gateway/internal/auth"
)

func main() {
	if len(os.Args) != 2 || os.Args[1] == "" {
		fmt.Fprintln(os.Stderr, "usage: keygen <client-id>")
		os.Exit(2)
	}
	key, hash, err := auth.NewKey()
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
	fmt.Printf("Client: %s\n", os.Args[1])
	fmt.Printf("API key:  %s   (shown once; give it to the client)\n", key)
	fmt.Printf("Config:   GATEWAY_API_KEYS=%s:%s\n", os.Args[1], hash)
	fmt.Println("(multiple clients: comma-separate the id:hash pairs)")
}
