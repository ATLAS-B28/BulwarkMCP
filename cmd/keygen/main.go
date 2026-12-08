package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"regexp"

	"github.com/ATLAS-B28/mcp-gateway/internal/auth"
)

var validID = regexp.MustCompile(`^[A-Za-z0-9._-]{1,64}$`)

func main() {
	asJson := flag.Bool("json", false, "print machine-readable JSON")
	flag.Usage = func() { fmt.Fprintln(os.Stderr, "usage: keygen [-json] <client-id>") }
	flag.Parse()

	if flag.NArg() != 1 || !validID.MatchString(flag.Arg(0)) {
		fmt.Fprintln(os.Stderr, "client id must be 1-64 characters of letters, digits, '.', '_' or '-'")
		flag.Usage()
		os.Exit(2)
	}
	client := flag.Arg(0)

	key, hash, err := auth.NewKey()
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
	if *asJson {
		_ = json.NewEncoder(os.Stdout).Encode(map[string]string{
			"client": client,
			"key":    key,
			"config": client + ":" + hash,
		})
		return
	}
	fmt.Printf("Client: %s\n", client)
	fmt.Printf("API Key: %s (shown once; gice it to the client)\n", key)
	fmt.Printf("Config:   GATEWAY_API_KEYS=%s:%s\n", client, hash)
	fmt.Println("(multiple clients: comma-separate the id:hash pairs)")
}
