//! The runner of the conformance corpus:
//! `cargo test --test conformance -- [DIRECTORY PREFIX] [--fixture-root DIRECTORY]`.

#[path = "support/fixtures.rs"]
pub mod fixtures;

use std::{
    path::Path,
    process::{Command, ExitCode},
};

/// `child` starts this program again to do one job on a path.
pub fn run(arguments: &[String], child: impl Fn(&str, &Path) -> Command) -> Result<(), String> {
    match arguments.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        ["--fixture", directory] => return fixtures::check_fixture(Path::new(directory)),
        ["--decoy", root] => return fixtures::write_decoy_catalog(Path::new(root)),
        ["--fixture" | "--decoy", ..] => {
            return Err("invalid internal fixture arguments".to_owned());
        }
        _ => {}
    }
    let mut root = fixtures::crate_root().join("fixtures");
    let mut prefix = None;
    let mut arguments = arguments.iter();
    while let Some(argument) = arguments.next() {
        if argument == "--fixture-root" {
            root = arguments
                .next()
                .ok_or("--fixture-root requires a directory")?
                .into();
        } else if argument.starts_with('-') || prefix.replace(argument.as_str()).is_some() {
            return Err(
                "expected one directory prefix and optional --fixture-root path".to_owned(),
            );
        }
    }
    let selected = fixtures::discover(&root, prefix)?;
    for directory in &selected {
        fixtures::run_fixture(directory, fixtures::FIXTURE_TIMEOUT, &child)
            .map_err(|e| format!("{}: {e}", directory.display()))?;
        println!("PASS {}", fixtures::portable_name(&root, directory)?);
    }
    println!("{} conformance fixtures passed", selected.len());
    Ok(())
}

fn main() -> ExitCode {
    let arguments: Vec<_> = std::env::args().skip(1).collect();
    let executable = std::env::current_exe().expect("the path of this program");
    let child = |job: &str, path: &Path| {
        let mut command = Command::new(&executable);
        command.arg(format!("--{job}")).arg(path);
        command
    };
    match run(&arguments, child) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{}", error.chars().take(2048).collect::<String>());
            ExitCode::FAILURE
        }
    }
}
