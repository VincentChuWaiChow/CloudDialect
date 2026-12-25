#[path = "support/fixtures.rs"]
mod fixtures;

use std::{
    path::Path,
    process::{Command, ExitCode},
};

fn run() -> Result<(), String> {
    let arguments: Vec<_> = std::env::args().skip(1).collect();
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
    let executable = std::env::current_exe().map_err(|e| e.to_string())?;
    let child = |job: &str, path: &Path| {
        let mut command = Command::new(&executable);
        command.arg(format!("--{job}")).arg(path);
        command
    };
    for directory in &selected {
        fixtures::run_fixture(directory, fixtures::FIXTURE_TIMEOUT, child)
            .map_err(|e| format!("{}: {e}", directory.display()))?;
        println!("PASS {}", fixtures::portable_name(&root, directory)?);
    }
    println!("{} conformance fixtures passed", selected.len());
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{}", error.chars().take(2048).collect::<String>());
            ExitCode::FAILURE
        }
    }
}
