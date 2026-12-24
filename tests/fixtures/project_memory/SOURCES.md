# Measurement fixtures for the project memory split

- `template-120.md`: MinniCode's /init template filled to the 120-line warning; invented content.
- `public-graphframes.md`: graphframes/graphframes `AGENTS.md` at commit
  2571f40b7a35f63588251422296b9d81c066b35f, Apache-2.0. Verbatim (it held no em dashes).
- `public-cli.md`: exoscale/cli `AGENTS.md` at commit 628bd5499907079ca8bedbd1db9f42151a9f9fc8,
  Apache-2.0. Em dashes replaced by hyphens (repo rule; one); otherwise verbatim.
- `public-gg.md`: gogpu/gg `AGENTS.md` at commit a8690d0cfab662ec111f4ea5f95c1a832f5883dd, MIT.
  Em dashes replaced by hyphens (repo rule; six); otherwise verbatim.

## Licences and notices

Read from each repository at the recorded commit (2026-10-13). The fixtures are kept under
their own licences, not MinniCode's; these notices go with them. The Apache License, Version 2.0 is
in `LICENSE-APACHE-2.0.txt` beside this file, unmodified from
https://www.apache.org/licenses/LICENSE-2.0.txt.

- `public-graphframes.md`: Apache License, Version 2.0 (`LICENSE`). The `LICENSE` file carries
  only the licence's appendix template (`Copyright [yyyy] [name of copyright owner]`), no
  filled-in copyright line. Its `NOTICE` file says, in part: "This project contains the code of
  Apache Spark GraphX that has the following NOTICE: Copyright 2014-2025 The Apache Software
  Foundation. This product includes software developed at The Apache Software Foundation
  (http://www.apache.org/)." It also notes that the project uses the LDBC datasets, licensed
  under the Apache Software License, Version 2.0. Copyright in the file itself: the
  graphframes contributors.
- `public-cli.md`: Apache License, Version 2.0 (`LICENSE`). The repository has no `NOTICE`
  file and its `LICENSE` holds no copyright line. Copyright in the file itself: the
  exoscale/cli contributors (Exoscale).
- `public-gg.md`: MIT License (`LICENSE`): "Copyright (c) 2025 Andrey Kolkov and GoGPU
  Contributors". The MIT permission notice applies to this copy; it is at the end of this file.

The three sandbox MINNI.md files the design names were skipped: the sandbox is not checked out
on the machine that built this (section 14, item 3).

## The MIT License of `public-gg.md`

```
MIT License

Copyright (c) 2025 Andrey Kolkov and GoGPU Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
