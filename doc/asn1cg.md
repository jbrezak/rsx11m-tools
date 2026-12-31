# asn1cg: ASN.1 to MACRO-11 DER encoders and decoders

`tools/asn1cg.py` reads an ASN.1 module and a JSON profile and writes MACRO-11 code that decodes and encodes the DER (the strict subset of BER) of the
types you select, for tasks that have no ASN.1 library: Kerberos messages, X.509 certificates, PKCS#10 requests.  The generated code works on slices of
the message in place and reports success in the carry bit (clear is success).  asn1cg is not an ASN.1 compiler: it generates what the profile asks for
and stays out of policy (certificate validation, name matching).

<!-- toc -->

- [1. Use](#1-use)
- [2. The profile](#2-the-profile)
- [3. Limits](#3-limits)
- [4. Where it is used](#4-where-it-is-used)
- [References](#references)

<!-- /toc -->

## 1. Use

    asn1cg.py -p PROFILE.json [-o OUTDIR] MODULE.asn1

    python3 tools/asn1cg.py -p tests/asn1/profiles_full_kerb.json -o out tests/asn1/krb5.asn1

`tests/asn1/` holds the Kerberos V5 module (`krb5.asn1`, the ASN.1 extracted from the IETF Kerberos 5 specification, RFC 4120) and the profile the Kerberos port uses; the generated sources of that
port are the reference for what a full profile produces.  The output directory gets, per selected type, a decoder source (`...d.mac`) and an encoder
source (`...e.mac`), and one shared sidecar of macros and offsets (`krb5def.mac`).  File names are 8.3-safe and derived from the type name.  Assemble them
with `macro11` like any other source.

## 2. The profile

A profile is a JSON file.  Two forms, which can be mixed.

**Automatic**: name the root types and let asn1cg include every type they reach:

    { "select": ["*"],
      "auto": {
        "roots": ["AS-REQ", "AS-REP", "Ticket", "Authenticator"],
        "closure": "type",
        "emit": { "per_type_module": true, "encode": true, "decode": true },
        "field_policy": { "constructed": "tlv_slice", "sequence_of": "tlv_slice",
                          "leafs": "auto", "expand": ["EncryptedData", "Authenticator"] } },
      "profiles": {} }

`field_policy` says how a field is presented: a constructed value or a `SEQUENCE OF` as a TLV slice (the code that handles it decodes it in turn),
leaf values by their type (`leafs: auto`), and the types in `expand` are decoded field by field instead.

**Explicit**: one profile per root type, listing the fields wanted by path:

    { "select": ["x509_cert_tls"],
      "profiles": { "x509_cert_tls": {
          "module": "X509TLS", "root": "Certificate", "decode": true, "encode": false,
          "fields": [ { "path": "tbsCertificate",       "kind": "tlv_slice" },
                      { "path": "signatureAlgorithm",   "kind": "tlv_slice" } ] } } }

`module` is checked against the name of the ASN.1 module; several profiles for different roots of one module each give their own source.  The kinds
of a field are `int32` (INTEGER, ENUMERATED, BOOLEAN), `slice` (octet, bit, character strings and OBJECT IDENTIFIER as address and length),
`gentime_slice` (UTCTime and GeneralizedTime) and `tlv_slice` (the whole tag, length and value, for containers and for opaque values that you hand to
other code).  `"encode": false` leaves out the size and emit routines of a profile.

## 3. Limits

- DER only, one-byte tags.  Decoder navigation uses EXPLICIT context tags; a field without a context tag (a bare SEQUENCE member) is not reached by
  the encoder, so use `tlv_slice` at the container and a small hand-written wrapper.
- All error paths are absolute jumps, so a long profile is safe from branch-range errors; asn1cg warns when a profile exceeds 64 fields, as a reminder
  to check the size of the generated program section.
- Names are limited by RAD50 and the 8.3 file rule; they are derived and hashed, not chosen.

## 4. Where it is used

The Kerberos port generates its message code with the automatic profile above; the HTTPS and ACME work uses the explicit form for X.509 certificates
and PKCS#10 requests.  The MS-RPC side of the same family of generators is [idl2ndr](idl2ndr.md) (IDL to NDR), which shares the conventions for
generated names and the carry-bit result.

## References

- ITU-T X.680 (ASN.1 notation) and X.690 (BER, CER and DER encoding rules).
- RFC 4120, The Kerberos Network Authentication Service (V5), IETF: the source of the ASN.1 module in `tests/asn1/krb5.asn1`.
- RFC 5280 (X.509 certificates) and RFC 2986 (PKCS#10).
- RSX-11M-PLUS MACRO-11 Language Reference Manual (local labels, `^X` radix) for the generated code.
